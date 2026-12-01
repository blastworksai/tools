# SKILLS-309 fixes 7 and 8 in mailbox_worker.ps1, run on Windows.
# Fix 7: ID checks are case-sensitive and anchored with \z, so a trailing line feed or
#        uppercase hex is refused (reply IDs, assignment digest, custom field names, Handle, Owner).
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
$tokens=$null; $errors=$null
foreach ($file in @($workerPath,(Resolve-Path -LiteralPath $HelpersPath).Path)) {
 $ast=[Management.Automation.Language.Parser]::ParseFile($file,[ref]$tokens,[ref]$errors)
 if ($errors.Count -ne 0) { throw ($errors | Out-String) }
 # The worker's functions, then the shared test helpers (Fixture, ReplyBytes, InstallReply, ReadReply, Worker...).
 foreach ($definition in $ast.FindAll({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst]},$false)) {
  . ([scriptblock]::Create($definition.Extent.Text))
 }
}
$testRoot=Join-Path ([IO.Path]::GetTempPath()) ('spawn-reply-ids-'+[Guid]::NewGuid().ToString('N'))
$null=[IO.Directory]::CreateDirectory($testRoot)
$Root=$testRoot; $Owner='regression_owner_1234'; $script:capacityDepth=0; $script:gateWaitMs=0
$engine=(Get-Process -Id $PID).Path
$children=New-Object 'System.Collections.Generic.List[System.Diagnostics.Process]'
$results=New-Object 'System.Collections.Generic.List[string]'; $failed=0
function Outcome([scriptblock]$Operation) {
 try { $null=& $Operation; return 'accepted' } catch { return ((($_.Exception.Message -split "`n")[0]) -replace '^exit \d+: ','').Trim() }
}
function Case([string]$Name,[string]$Expected,[scriptblock]$Operation) {
 $actual=Outcome $Operation
 $ok=($actual -ceq $Expected); if (-not $ok) { $script:failed++ }
 $results.Add(('{0} {1}: expected {2}, got {3}' -f $(if ($ok) {'PASS'} else {'FAIL'}),$Name,$Expected,$actual))
}
function Reply([scriptblock]$Change) {
 Fixture; $reply=Decode (ReplyBytes 1); & $Change $reply
 InstallReply (Encode $reply) 1
 return ,(ReadReply)
}
function Template([string]$FieldName) {
 $p=@{owner_id='owner';owner_generation=1;activation_token='token';proposal_id='proposal';kind='new_source';new_project_name='project'
      source=@{kind='template';template_id='template';revision='r1';input='text';custom_fields=@{$FieldName='value'}}}
 ProposedWork $p
}
function Entry([string]$UseHandle,[string]$UseOwner) {
 Fixture
 $args=@('-Root:',$Root,'-Handle:',$UseHandle,'-Owner:',$UseOwner,'-Mode:','consume')
 $result=FinishHelper (StartHelper $workerPath $args '')
 # Some modes print the refusal code on stdout with exit 0; either stream counts.
 $text=($result.out+$result.err).Trim()
 # pwsh 7 wraps an uncaught throw in a coloured banner; the code is still in the text (as the main suite checks).
 if ($text -match '(binding_mismatch|invalid_schema)') { throw $Matches[1] }
 if ($result.code -ne 0) { throw ('exit '+$result.code+': '+$text) }
 return 'accepted'
}
try {
 $lf=[string][char]10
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
 Case 'assignment digest uppercase' 'invalid_schema' { Reply {param($r) $r.payload.assignment_sha256=('A'*64)} }
 Case 'assignment digest trailing LF' 'invalid_schema' { Reply {param($r) $r.payload.assignment_sha256=('a'*64)+$lf} }
 Case 'custom field name trailing LF' 'invalid_schema' { Template ('my-field'+$lf) }
 Case 'custom field name uppercase' 'invalid_schema' { Template 'My-field' }
 Case 'startup Handle trailing LF' 'binding_mismatch' { Entry ($Handle+$lf) $Owner }
 Case 'startup Owner trailing LF' 'binding_mismatch' { Entry $Handle ($Owner+$lf) }
 Case 'startup exact Handle and Owner' 'accepted' { Entry $Handle $Owner }
} finally {
 foreach ($child in $children) { if (-not $child.HasExited) { $child.Kill(); $child.WaitForExit() }; $child.Dispose() }
 Remove-Item -LiteralPath $testRoot -Recurse -Force
}
[Console]::Out.WriteLine(('engine {0} {1}; worker {2}' -f $PSVersionTable.PSEdition,$PSVersionTable.PSVersion,(Hash ([IO.File]::ReadAllBytes($workerPath))).Substring(0,12)))
foreach ($line in $results) { [Console]::Out.WriteLine($line) }
[Console]::Out.WriteLine(('{0} of {1} cases passed' -f ($results.Count-$failed),$results.Count))
if ($failed) { exit 1 }
