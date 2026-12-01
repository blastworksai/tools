# SKILLS-309 fixes 7 and 8 in mailbox_worker.ps1, run on Windows.
# Fix 7: ID checks are case-sensitive and anchored with \z, so a trailing line feed or
#        uppercase hex is refused (reply IDs, assignment digest, custom field names, Handle, Owner).
#        Case-insensitive .NET matching treats the Kelvin sign (U+212A) as the letter k, so each
#        mixed-case ID also gets a Kelvin-sign case that only the case-sensitive check refuses.
# Fix 8: a reply's header fields are checked before its binding values (missing = invalid_schema),
#        and a bad action_id is invalid_schema, not binding_mismatch.
# Run explicitly on Windows: powershell -NoProfile -File tests/mailbox_reply_ids.ps1 (pwsh works too).
# Uses private temporary mailboxes only. -WorkerPath points it at another worker copy, for example
# the one before SKILLS-309, to show the cases fail there. Prints one line per case; exit 1 on any failure.
param([string]$WorkerPath=(Join-Path (Split-Path -Parent $PSScriptRoot) 'mailbox_worker.ps1'),[string]$HelpersPath=(Join-Path $PSScriptRoot 'mailbox_helpers.ps1'))
$ErrorActionPreference='Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Windows only.' }
$utf8=New-Object Text.UTF8Encoding($false,$true)
$workerPath=(Resolve-Path -LiteralPath $WorkerPath).Path
# The worker's functions, then the shared helpers (Fixture, ReplyBytes, InstallReply, ReadReply,
# StartHelper, FinishHelper...): top-level declarations only, so no nested declaration replaces a
# function under test and nothing from either file's own body runs.
foreach ($file in @($workerPath,(Resolve-Path -LiteralPath $HelpersPath).Path)) {
 $tokens=$null; $errors=$null
 $ast=[Management.Automation.Language.Parser]::ParseFile($file,[ref]$tokens,[ref]$errors)
 if ($errors.Count -ne 0) { throw ($errors | Out-String) }
 foreach ($statement in $ast.EndBlock.Statements) {
  if ($statement -is [Management.Automation.Language.FunctionDefinitionAst]) { . ([scriptblock]::Create($statement.Extent.Text)) }
 }
}
$Owner='regression_owner_1234'; $script:capacityDepth=0; $script:gateWaitMs=0
$engine=(Get-Process -Id $PID).Path
$children=New-Object 'System.Collections.Generic.List[System.Diagnostics.Process]'
$results=New-Object 'System.Collections.Generic.List[string]'; $failed=0
$testRoot=$null
# 'accepted' only when the operation returned; a refusal is always 'refused <first line>'.
function Outcome([scriptblock]$Operation) {
 try { $null=& $Operation; return 'accepted' } catch { return ('refused '+($_.Exception.Message -split "`n")[0].Trim()) }
}
function Case([string]$Name,[string]$Expected,[scriptblock]$Operation) {
 $actual=Outcome $Operation
 $want=$Expected; if ($Expected -cne 'accepted') { $want='refused '+$Expected }
 $ok=($actual -ceq $want); if (-not $ok) { $script:failed++ }
 $results.Add(('{0} {1}: expected {2}, got {3}' -f $(if ($ok) {'PASS'} else {'FAIL'}),$Name,$Expected,$actual))
}
# Installs one reply and reads it in process. A refusal must leave the journal untouched, in memory
# and on disk, so a later check (such as the ACK's) cannot be what refused it.
function Reply([scriptblock]$Change) {
 Fixture; $reply=Decode (ReplyBytes 1); & $Change $reply
 # The transport carries the reply's own message_id, so a malformed one reaches the reply check.
 $bytes=Encode $reply; InstallReply $bytes 1 ([string]$reply.message_id)
 $disk=[Convert]::ToBase64String((ReadFile $journalPath 1572864)); $next=$journal.reply_next; $consumed=@($journal.consumed).Count
 try { $read=ReadReply }
 catch {
  if ($journal.reply_next -ne $next -or @($journal.consumed).Count -ne $consumed) { throw ('journal changed before the refusal: '+$_.Exception.Message) }
  if ([Convert]::ToBase64String((ReadFile $journalPath 1572864)) -cne $disk) { throw ('journal file changed before the refusal: '+$_.Exception.Message) }
  throw
 }
 if ([Convert]::ToBase64String([byte[]]$read) -cne [Convert]::ToBase64String($bytes)) { throw 'reply bytes differ from the installed reply' }
}
function Template([string]$FieldName) {
 $p=@{owner_id='owner';owner_generation=1;activation_token='token';proposal_id='proposal';kind='new_source';new_project_name='project'
      source=@{kind='template';template_id='template';revision='r1';input='text';custom_fields=@{$FieldName='value'}}}
 ProposedWork $p
}
# Starts the worker against this case's own mailbox. A refusal must exit nonzero with empty stdout, and
# the whole of stderr (ANSI codes removed) must be exactly one error record with a one-line message.
# -Prefix and -FixtureOwner build the mailbox and journal with the tested Handle and Owner, so only the
# ID check can refuse; the suffixes are added after the mailbox exists.
function Entry([string]$HandleSuffix='',[string]$OwnerSuffix='',[string]$Prefix='box_',[string]$FixtureOwner=$Owner) {
 $saved=$script:Owner; $script:Owner=$FixtureOwner
 try { Fixture $Prefix } finally { $script:Owner=$saved }
 $args=@('-Root:',$Root,'-Handle:',($Handle+$HandleSuffix),'-Owner:',($FixtureOwner+$OwnerSuffix),'-Mode:','consume')
 $result=FinishHelper (StartHelper $workerPath $args '')
 if ($result.code -eq 0) {
  if ($result.out.Length -gt 0 -or $result.err.Length -gt 0) { throw ('exit 0 with output: '+($result.out+$result.err).Trim()) }
  return 'accepted'
 }
 if ($result.out.Length -gt 0) { throw ('refusal wrote stdout: '+$result.out.Trim()) }
 $lines=@(($result.err -replace "\x1b\[[0-9;]*m",'') -split "\r?\n" | ForEach-Object { $_.Trim() } | Where-Object { $_.Length -gt 0 })
 $text=$lines -join ' / '
 if ($PSVersionTable.PSEdition -eq 'Desktop') {
  # <message> / At <path>:<n> char:<n> / + <source> / + ~~~ / + CategoryInfo : ... / + FullyQualifiedErrorId : <message>
  if ($lines.Count -ne 6 -or -not $lines[1].StartsWith('At ') -or -not $lines[2].StartsWith('+ ') -or $lines[3] -notmatch '^\+\s*~+$' -or
      -not $lines[4].StartsWith('+ CategoryInfo') -or $lines[5] -cne ('+ FullyQualifiedErrorId : '+$lines[0])) { throw ('unexpected error shape: '+$text) }
  throw $lines[0]
 }
 # Exception: <path>:<n> / Line | / <n> | <source> / | ~~~ / | <message>
 if ($lines.Count -ne 5 -or -not $lines[0].StartsWith('Exception: ') -or $lines[1] -cne 'Line |' -or $lines[2] -notmatch '^\d+ \|' -or
     $lines[3] -notmatch '^\|\s*~+$' -or $lines[4] -notmatch '^\|\s*\S') { throw ('unexpected error shape: '+$text) }
 throw ($lines[4] -replace '^\|\s*','')
}
try {
 $testRoot=Join-Path ([IO.Path]::GetTempPath()) ('spawn-reply-ids-'+[Guid]::NewGuid().ToString('N'))
 $null=[IO.Directory]::CreateDirectory($testRoot); $Root=$testRoot
 $lf=[string][char]10; $kelvin=[string][char]0x212A
 # Controls: unchanged behaviour.
 Case 'valid reply' 'accepted' { Reply {param($r)} }
 Case 'present worker_id differs' 'binding_mismatch' { Reply {param($r) $r.worker_id='other_worker'} }
 Case 'action_revision 0' 'binding_mismatch' { Reply {param($r) $r.action_revision=0} }
 Case 'custom field lowercase name' 'accepted' { Template 'my-field' }
 # Fix 8: header fields before binding values; action_id is a schema check.
 Case 'missing work_id' 'invalid_schema' { Reply {param($r) $r.Remove('work_id')} }
 Case 'missing worker_id' 'invalid_schema' { Reply {param($r) $r.Remove('worker_id')} }
 Case 'extra header field' 'invalid_schema' { Reply {param($r) $r['extra']=1} }
 Case 'action_id empty' 'invalid_schema' { Reply {param($r) $r.action_id=''} }
 Case 'action_id number' 'invalid_schema' { Reply {param($r) $r.action_id=5} }
 Case 'action_id with space' 'invalid_schema' { Reply {param($r) $r.action_id='bad id'} }
 # Fix 7: trailing line feed and case.
 Case 'action_id trailing LF' 'invalid_schema' { Reply {param($r) $r.action_id='action'+$lf} }
 Case 'message_id trailing LF' 'invalid_schema' { Reply {param($r) $r.message_id='reply_1'+$lf} }
 Case 'report_request valid' 'accepted' { Reply {param($r) $r.kind='report_request'; $r.payload=@{request_id='request';requested_kind='HEARTBEAT';reason='why'}} }
 Case 'request_id trailing LF' 'invalid_schema' { Reply {param($r) $r.kind='report_request'; $r.payload=@{request_id='request'+$lf;requested_kind='HEARTBEAT';reason='why'}} }
 Case 'owner_decision valid' 'accepted' { Reply {param($r) $r.kind='owner_decision'; $r.gate_id='gate'; $r.gate_revision=1; $r.payload=@{choice_id='choice';answer='yes'}} }
 Case 'gate_id trailing LF' 'invalid_schema' { Reply {param($r) $r.kind='owner_decision'; $r.gate_id='gate'+$lf; $r.gate_revision=1; $r.payload=@{choice_id='choice';answer='yes'}} }
 Case 'choice_id trailing LF' 'invalid_schema' { Reply {param($r) $r.kind='owner_decision'; $r.gate_id='gate'; $r.gate_revision=1; $r.payload=@{choice_id='choice'+$lf;answer='yes'}} }
 Case 'action_id Kelvin sign' 'invalid_schema' { Reply {param($r) $r.action_id='action'+$kelvin} }
 Case 'message_id Kelvin sign' 'invalid_schema' { Reply {param($r) $r.message_id='reply_1'+$kelvin} }
 Case 'request_id Kelvin sign' 'invalid_schema' { Reply {param($r) $r.kind='report_request'; $r.payload=@{request_id='request'+$kelvin;requested_kind='HEARTBEAT';reason='why'}} }
 Case 'gate_id Kelvin sign' 'invalid_schema' { Reply {param($r) $r.kind='owner_decision'; $r.gate_id='gate'+$kelvin; $r.gate_revision=1; $r.payload=@{choice_id='choice';answer='yes'}} }
 Case 'choice_id Kelvin sign' 'invalid_schema' { Reply {param($r) $r.kind='owner_decision'; $r.gate_id='gate'; $r.gate_revision=1; $r.payload=@{choice_id='choice'+$kelvin;answer='yes'}} }
 Case 'assignment digest uppercase' 'invalid_schema' { Reply {param($r) $r.payload.assignment_sha256=('A'*64)} }
 Case 'assignment digest trailing LF' 'invalid_schema' { Reply {param($r) $r.payload.assignment_sha256=('a'*64)+$lf} }
 Case 'custom field name trailing LF' 'invalid_schema' { Template ('my-field'+$lf) }
 Case 'custom field name uppercase' 'invalid_schema' { Template 'My-field' }
 Case 'startup Handle trailing LF' 'binding_mismatch' { Entry -HandleSuffix $lf }
 Case 'startup Owner trailing LF' 'binding_mismatch' { Entry -OwnerSuffix $lf }
 Case 'startup Handle Kelvin sign' 'binding_mismatch' { Entry -Prefix ('box'+$kelvin+'_') }
 Case 'startup Owner Kelvin sign' 'binding_mismatch' { Entry -FixtureOwner ($Owner+$kelvin) }
 Case 'startup exact Handle and Owner' 'accepted' { Entry }
} finally {
 # Every cleanup step runs even if an earlier one fails.
 foreach ($child in $children) {
  try {
   if (-not $child.HasExited) { $child.Kill(); if (-not $child.WaitForExit(5000)) { $failed++; $results.Add('FAIL cleanup: helper '+$child.Id+' still running after kill') } }
  } catch { $failed++; $results.Add('FAIL cleanup: '+$_.Exception.Message) }
  try { $child.Dispose() } catch { }
 }
 if ($null -ne $testRoot -and (Test-Path -LiteralPath $testRoot)) {
  try { Remove-Item -LiteralPath $testRoot -Recurse -Force } catch { $failed++; $results.Add('FAIL cleanup: '+$_.Exception.Message) }
 }
}
[Console]::Out.WriteLine(('engine {0} {1}; worker {2}' -f $PSVersionTable.PSEdition,$PSVersionTable.PSVersion,(Hash ([IO.File]::ReadAllBytes($workerPath))).Substring(0,12)))
foreach ($line in $results) { [Console]::Out.WriteLine($line) }
[Console]::Out.WriteLine(('{0} of {1} cases passed' -f ($results.Count-$failed),$results.Count))
if ($failed) { exit 1 }
