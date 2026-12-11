"""Text checks for the idea skill documents."""
import json
from pathlib import Path
import re
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "idea" / "scripts"))
import idea_domain as domain
SKILL = (ROOT / "idea" / "SKILL.md").read_text()
COMMANDS = (ROOT / "idea" / "references" / "commands.md").read_text()
METHODS = (ROOT / "idea" / "references" / "methods.md").read_text()
STEPS = ["Capture", "Priorities", "Methods", "Discovery", "Exploration", "Visualize", "Assess", "Review"]


def section(text, heading):
    match = re.search(r"^### " + re.escape(heading) + r"\n(.*?)(?=^#{1,3} |\Z)", text, re.S | re.M)
    assert match, heading
    return match.group(1)


class SkillTextTests(unittest.TestCase):
    def test_skill_names_the_system_browser_flag(self):
        self.assertIn("--browser system", SKILL)

    def test_capture_prefill_paragraph(self):
        flat = " ".join(SKILL.split())
        for needle in ("`--workspace-name`", "`--workspace-path`", "`browser-open`",
                       "Never ask the operator for a path only to prefill it, and never guess one",
                       "Do not pass them together with `--resume`"):
            self.assertIn(needle, flat)

    def test_apiv_framing_line(self):
        self.assertIn("This is Align, the A of APIV (Align · Plan · Implement · Verify); /glitch-plan is the P", SKILL)

    def test_eight_steps_in_order(self):
        line = next(l for l in SKILL.splitlines() if l.startswith("The browser flow has eight steps"))
        positions = [line.index(name) for name in STEPS]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("eight steps", COMMANDS)

    def test_session_room_paragraph(self):
        line = next(l for l in SKILL.splitlines() if l.startswith("**Session room.**"))
        body = " ".join(line.split())
        self.assertIn("A store keeps 8 sessions", body)
        self.assertRegex(body, r"reached Review frees itself.{0,80}unless its tab or agent is still open")
        self.assertRegex(body, r"`binding_capacity`.{0,200}ask which one to discard; never pick one yourself")
        self.assertRegex(body, r"`session-discard --binding <binding_id>`.{0,40}`session_in_use`.{0,160}`--confirm` only on their explicit yes")
        self.assertIn("session-open --resume", body)
        self.assertRegex(body, r"`session-open --resume <binding_id>` returns `binding_not_found`.{0,60}freed or discarded.{0,80}one line.{0,40}open a new session.{0,60}ideas are still in the store")
        self.assertRegex(" ".join(COMMANDS.split()), r"`binding_not_found`\. The same code from `session-open --resume binding_ID`.{0,120}freed.{0,80}discarded.{0,80}new session")
        self.assertIn("`sessions`", COMMANDS)
        self.assertIn("`session-discard --binding binding_ID", COMMANDS)

    def test_methods_recommends_only_when_asked_and_never_in_a_fill(self):
        methods = section(SKILL, "Methods")
        self.assertTrue(methods.strip())
        body = " ".join(methods.split())
        self.assertRegex(body, r"(?i)recommend\w* (only )?when the operator asks.{0,200}terminal only.{0,200}never in a fill")
        self.assertRegex(body, r"(?i)unasked.{0,80}nothing beyond the memory line")
        for status in ("found", "varied", "searched_no_preference", "unavailable", "error"):
            self.assertIn("`%s`" % status, methods)

    def test_stop_list_codes(self):
        text = section(SKILL, "Refusals, release and stops")
        stop = next(l for l in text.splitlines() if l.startswith("**Stop list.**"))
        for code in ("agent_unavailable", "owner_unavailable", "unsupported_idea_version"):
            self.assertIn(code, stop)
        self.assertIn("request_cancelled", text)
        self.assertIn("is not a stop", stop)
        hand = next(l for l in text.splitlines() if l.startswith("**Hand release.**"))
        self.assertIn("keep polling `events`", hand)

    def test_notice_relayed_verbatim(self):
        text = section(SKILL, "Refusals, release and stops")
        flat = " ".join(SKILL.split())
        self.assertRegex(flat, r"\*\*Updated ideas\.\*\*.{0,500}carries `notice`, relay it verbatim to the operator as one line")
        self.assertRegex(flat, r"Never reword it.{0,120}when there is no `notice`, say nothing about updates")
        stop = next(l for l in text.splitlines() if l.startswith("**Stop list.**"))
        self.assertRegex(" ".join(stop.split()), r"`unsupported_idea_version` now means this one idea could not be updated.{0,160}returned sentence verbatim")

    def test_methods_memory_shape(self):
        methods = section(SKILL, "Methods")
        self.assertIn("preferred_method", methods)
        self.assertIn('"memory"', methods)
        self.assertNotIn("{status,sources,rationale}", SKILL)
        self.assertNotIn("{status,sources,rationale}", COMMANDS)
        self.assertIn("preferred_method", COMMANDS)

    def test_terminal_work_and_exploration_truth(self):
        flat = " ".join(SKILL.split())
        worked = re.search(r"Discovery and Exploration are worked out WITH the operator[^.]*\.", flat)
        self.assertIsNotNone(worked)
        self.assertNotIn("method reason", worked.group(0))
        self.assertNotIn("selected method", SKILL)
        self.assertNotIn("can remain null", SKILL)
        self.assertIn("Capture and Priorities are the operator's alone", flat)
        self.assertIn("Visualize and Review happen in the page", flat)

    def test_discovery_questions_and_challenge(self):
        discovery = section(SKILL, "Discovery")
        questions = ["What is the problem?", "Who does it serve?", "How is it handled today?",
                     "What evidence says it is needed?", "What would kill it?"]
        positions = [discovery.index(q) for q in questions]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("real challenge", discovery)
        self.assertIn("Dig deeper", discovery)

    def test_exploration_order_and_stop(self):
        text = section(SKILL, "Exploration")
        order = ["desired result", "alternatives", "uncertainty and risk", "scope and why", "next slice"]
        positions = [text.index(o) for o in order]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("/glitch-plan's job", text)

    def test_exploration_names_explicit_empty_lists(self):
        flat = " ".join(section(SKILL, "Exploration").split())
        self.assertIn("`assumptions`", flat)
        self.assertIn("`learning`", flat)
        self.assertIn("an empty list (`[]`), never null", flat)
        self.assertIn("never omit", flat)

    def test_assess_names_the_seven_keys(self):
        assess = section(SKILL, "Assess")
        for key in ("method", "version", "inputs", "basis", "assumptions", "confidence", "provenance"):
            self.assertIn("`%s`" % key, assess)

    def test_no_shape_verb_left(self):
        for name, text in (("SKILL.md", SKILL), ("commands.md", COMMANDS)):
            self.assertIsNone(re.search(r"(?i)\bshape\b", text), name)
        self.assertIn("`exploration`", COMMANDS)

    def test_no_cd_chain_in_examples(self):
        for text in (SKILL, COMMANDS):
            self.assertIsNone(re.search(r"\bcd [^\n]*&&", text))

    def test_launch_paragraph_names_fragment_pairing(self):
        launch = next(p for p in SKILL.split("\n\n") if p.startswith("**Launch.**"))
        flat = " ".join(launch.split())
        self.assertIn("#pair=", flat)
        self.assertIn("fallback_line", flat)
        self.assertRegex(flat, r"only (if|when) the operator (says|reports) the tab did not open paired")
        self.assertIn("session-open --resume", flat)
        self.assertNotIn("Tell the operator only the fallback code line", flat)

    def test_link_mode_paragraph_names_link_and_resume(self):
        para = next(p for p in SKILL.split("\n\n") if p.startswith("**Link mode"))
        flat = " ".join(para.split())
        self.assertIn("browser.link", flat)
        self.assertIn("--resume", flat)

    def test_tern_pane_road_names_opened_and_failure_warning(self):
        para = next(p for p in SKILL.split("\n\n") if p.startswith("**Tern pane road"))
        flat = " ".join(para.split())
        self.assertIn("browser.opened", flat)
        self.assertIn("tern_open_failed", flat)
        self.assertIn("browser.link", flat)

    def test_commands_document_tern_flag_and_five_failure_reasons(self):
        self.assertIn("--browser tern", COMMANDS)
        for reason in ("no_terminal", "plugin_no_answer", "open_failed", "no_result", "offer_failed"):
            self.assertIn("`" + reason + "`", COMMANDS)

    def test_ssh_mode_is_gone_from_skill_and_commands(self):
        for name, text in (("SKILL.md", SKILL), ("commands.md", COMMANDS)):
            lower = text.lower()
            self.assertNotIn("ssh mode", lower, name)
            for gone in ("ssh_open_failed", "ssh_client", "ssh_server_port", "--browser ssh"):
                self.assertNotIn(gone, lower, name)
            self.assertIsNone(re.search(r"`ssh_[a-z_]+`", lower), name)
            self.assertIsNone(re.search(r"\bssh_[a-z]", lower), name)


class VisualizeTextTests(unittest.TestCase):
    def test_visualize_section_documents_three_choices_and_prototype(self):
        viz = section(SKILL, "Visualize")
        for label in ("Visualize in Claude Design and import it back", "Prototype Here", "Skip visualization"):
            self.assertIn(label, viz)
        self.assertIn("prototype_skill", viz)
        self.assertIn("https://github.com/mattpocock/skills", viz)
        self.assertIn("prototype-serve", viz)
        self.assertRegex(" ".join(viz.split()), r"never installs")

    def test_visualize_names_asset_verb_and_background_serve(self):
        flat = " ".join(section(SKILL, "Visualize").split())
        self.assertRegex(flat, r"idea\.py asset --session")
        self.assertRegex(flat, r"prototype-serve.{0,120}runs until the session ends.{0,60}background")
        flat = " ".join(COMMANDS.split())
        self.assertIn("asset --session", flat)
        self.assertNotIn("see `idea.py --help`", flat)

    def test_prototype_link_is_private_and_used_as_printed(self):
        # SKILLS-158: the agent opens the keyed link exactly as printed and never stores or rebuilds it.
        flat = " ".join(SKILL.split())
        self.assertRegex(flat, r"`origin` is the prototype's private link.{0,80}key made for this launch.{0,120}`not found`")
        self.assertRegex(flat, r"Use `origin` exactly as printed.{0,60}never rebuild it from `port`.{0,60}never write it into")
        self.assertRegex(flat, r"new launch makes a new key")
        self.assertRegex(flat, r"relative links.{0,120}never `/app\.js`")
        commands = " ".join(COMMANDS.split())
        self.assertRegex(commands, r"`origin` is `http://127\.0\.0\.1:<port>/<key>/`")
        self.assertRegex(commands, r"without it, from any account, answers `not found`")
        self.assertRegex(commands, r"linked relatively")
        # The link never rides a command line: other accounts can read every command's arguments.
        self.assertRegex(flat, r"Show `origin` to the operator alone on its own line")
        self.assertRegex(flat, r"Never hand `origin` to a command.{0,200}arguments")
        self.assertNotIn("tab create --url <origin>", SKILL)
        self.assertNotRegex(flat, r"Open a second tab on `origin` \(")
        self.assertRegex(commands, r"Never pass `origin` to a command")
        self.assertRegex(flat, r"never write it into a `fill`, a `reply` to the page.{0,60}The one place it goes is your own message to the operator")
        self.assertRegex(flat, r"no `curl`.{0,80}no `echo` into a file.{0,80}or in its environment")
        self.assertRegex(flat, r"do not fetch the link yourself")
        self.assertRegex(commands, r"in your own message in the terminal.{0,80}one place it goes")
        self.assertRegex(commands, r"as an argument or in its environment")

    def test_commands_document_store_not_shared(self):
        # SKILLS-159: the agent shows the named error and its commands, and never widens the store itself.
        commands = " ".join(COMMANDS.split())
        self.assertRegex(commands, r"`store_not_shared`: a store command was refused permission.{0,200}`path`.{0,60}`store` and `fix`")
        self.assertRegex(commands, r"never run the commands yourself.{0,120}unseal")
        self.assertRegex(commands, r"run `list` to get this error with its path")

    def test_prototype_order_is_upload_fill_then_reply_last(self):
        order = r"upload both files.{0,200}then `?fill`?.{0,200}reply `?prototype_skill: \"available\"`? last.{0,200}unavailable\W{1,3} at once"
        self.assertRegex(" ".join(section(SKILL, "Visualize").split()), order)
        self.assertRegex(" ".join(COMMANDS.split()), order)
        self.assertNotRegex(" ".join(section(SKILL, "Visualize").split()), r"Your reply carries")

    def test_prototype_reply_waits_for_prototype_ready(self):
        rule = r"then `?fill`?.{0,200}look at the page.{0,200}reply `?prototype_skill: \"available\"`? last.{0,200}confirms.{0,120}Prototype ready.{0,600}request_cancelled.{0,40}request_closed.{0,200}(says|say) nothing more"
        self.assertRegex(" ".join(section(SKILL, "Visualize").split()), rule)
        self.assertRegex(" ".join(COMMANDS.split()), rule)

    def test_commands_document_prototype_serve_and_asset_door(self):
        self.assertIn("prototype-serve", COMMANDS)
        self.assertIn("/agent/v1/asset", COMMANDS)

    def test_not_applicable_is_gone(self):
        self.assertNotIn("not-applicable", SKILL)
        self.assertNotIn("not-applicable", COMMANDS)

    def test_docs_quote_the_pages_plain_design_words(self):
        # SKILLS-96: the skill speaks the page's words, and every label it quotes is on the page.
        page = (ROOT / "idea" / "web" / "steps" / "visualize.js").read_text()
        labels = ("Choose which files are the design", "Start another design from other files", "Use this design")
        for text in (section(SKILL, "Visualize"), COMMANDS):
            body = " ".join(text.split())
            for label in labels:
                self.assertIn('"' + label + '"', body)
                self.assertIn("'" + label + "'", page)
            self.assertRegex(body, r"uploading keeps a file with the idea and nothing more")
            self.assertRegex(body, r"never the store's names \(design set, membership, disposition, upload intent\)")


def flat(text):
    return " ".join(text.split())


class AgentProtocolTextTests(unittest.TestCase):
    """One protocol: fill for Method, Discovery, Exploration and Assess; respond only for visual_brief."""

    def test_one_protocol_line_fill_only_respond_for_visual_brief(self):
        for text in (SKILL, COMMANDS):
            self.assertRegex(flat(text), r"Method, Discovery, Exploration and Assess are answered with `fill` only.{0,200}`respond` is for `visual_brief` only")

    def test_method_memory_must_match_what_this_agent_filled(self):
        text = flat(SKILL)
        self.assertRegex(text, r"Method memory with found/no-preference must match the memory this connected agent filled into the open request \(or a recorded reply\)")
        self.assertNotIn("must match verified current-generation Memory or Method evidence", text)

    def test_no_respond_for_memory_or_assessment(self):
        self.assertNotRegex(flat(SKILL), r"respond.{0,40}carries only a memory claim")
        self.assertNotRegex(flat(SKILL), r"Respond to that request once")
        self.assertNotIn("For a Memory event", SKILL)
        self.assertNotRegex(flat(SKILL), r"(?i)reply with `?respond`? .{0,40}memory")

    def test_optional_exploration_fields_are_omitted_in_a_fill_and_null_in_the_file(self):
        rule = r"(?i)never send `null` as a fill field value.{0,200}leave out `investment` and `experiment`"
        self.assertRegex(flat(SKILL), rule)
        self.assertRegex(flat(COMMANDS), rule)
        self.assertRegex(flat(COMMANDS), r"next-slice file.{0,1500}`investment` and `experiment` as `null`")

    def test_five_empty_waits_have_a_next_action(self):
        rule = r"five consecutive empty waits.{0,200}tell the operator in one line you are pausing.{0,200}resume with `events`"
        self.assertRegex(flat(SKILL), rule)

    def test_review_sends_no_request_and_agent_unavailable_ends_the_run(self):
        rule = r"Review sends no request.{0,300}`agent_unavailable` .{0,40}means the run is over, not an error"
        self.assertRegex(flat(SKILL), rule)
        self.assertRegex(flat(COMMANDS), rule)

    def test_exploration_names_real_method_input_keys(self):
        text = flat(section(SKILL, "Exploration"))
        for key in ("question", "evidence", "success_criterion", "stop_rule", "cap", "unit", "boundary"):
            self.assertIn(key, text)
        self.assertNotIn("success and stop", text)

    def test_null_rule_names_every_documented_nested_null(self):
        for text in (SKILL, COMMANDS):
            body = flat(text)
            self.assertRegex(body, r"(?i)no top-level fill field may be null.{0,200}nested nulls.{0,120}`preferred_method`.{0,80}sketch item")
            self.assertNotRegex(body, r"(the one null allowed|The only null|the only null) is `preferred_method`")

    def test_review_tells_normal_end_from_failure(self):
        for text in (SKILL, COMMANDS):
            body = flat(text)
            self.assertRegex(body, r"Review sends no request.{0,900}Assess is accepted.{0,300}read-only `show`.{0,200}current_step`.{0,60}`review`.{0,300}stop list")

    def test_background_events_wait_keeps_the_lease_alive(self):
        for text in (SKILL, COMMANDS):
            body = flat(text)
            self.assertRegex(body, r"(?i)right after launch, start one background shell loop that runs `events` again by itself.{0,200}lease never lapses between turns.{0,200}(exits|wak).{0,120}only when a request is delivered or a stop code")
            self.assertRegex(body, r"(?i)never re-run waits.{0,80}turn by turn.{0,120}every 25 seconds")
        self.assertRegex(flat(SKILL), r"(?i)empty waits never reset the idle clock, so a forgotten session still pauses after 600 seconds")

    def test_events_loop_file_stays_private(self):
        """SKILLS-168: the loop's output file goes where only this account can read it, never a shared temp folder."""
        for text in (SKILL, COMMANDS):
            body = flat(text)
            self.assertRegex(body, r"(?i)the loop writes its file in a folder under this account's home that only this account can read.{0,20}mode 0700.{0,20}never a shared temp folder.{0,40}never the runtime folder")
            self.assertNotIn('/tmp', text)

    def test_capture_words_file_stays_private(self):
        """SKILLS-168: a retry wrote the operator's words into a shared project folder before capture."""
        for text in (SKILL, COMMANDS):
            self.assertRegex(flat(text), r"(?i)put that file in a folder under this account's home that only this account can read.{0,20}mode 0700.{0,20}never a shared temp folder or a shared project folder.{0,40}delete it once `capture` has saved the idea")

    def test_the_helper_runs_the_events_loop(self):
        """SKILLS-168: a slow agent let the lease lapse between the open and its own loop; the helper now runs it."""
        skill, commands = flat(SKILL), flat(COMMANDS)
        self.assertRegex(skill, r"(?i)\*\*Launch\.\*\* Run `browser-open` with `--follow <file>` \(a new file for each launch\) in the background.{0,200}starts `events --after 0` at once in the same process")
        self.assertRegex(skill, r"(?i)that loop is the helper's own: launch with `--follow <file>`.{0,300}never write a loop script of your own")
        self.assertRegex(skill, r"(?i)on delivery, restart the loop at once.{0,80}`events --session <id> --after <sequence> --follow <file>`")
        self.assertRegex(commands, r"(?i)`session-open`, `browser-open` and `events` take `--follow FILE`")
        self.assertRegex(commands, r"(?i)`agent_transport_timeout` and `busy` are waited again from the same cursor, up to three in a row")
        self.assertRegex(commands, r"(?i)before a session opens or the owner is contacted, a folder another account can open.{0,120}\(`follow_not_private`")
        for body in (skill, commands):
            self.assertRegex(body, r"(?i)`--follow` on a system without POSIX descriptor checks, such as native Windows.{0,80}`follow_unsupported`")
            self.assertNotRegex(body, r"(?i)system other than Linux")
            self.assertRegex(commands, r"(?i)without `--follow`, this command performs one wait per invocation")
            self.assertNotRegex(body, r"(?i)refuses any other place")
        self.assertRegex(commands, r"(?i)in Orca mode `--follow` is `usage`, as it is with `--reconnect`")
        self.assertRegex(commands, r"(?i)a launch needs a new FILE.{0,80}`follow_exists`, before any session opens")
        self.assertRegex(commands, r"(?i)with `--follow`, `--timeout` must be at least 1 second")
        for body in (skill, commands):
            self.assertNotRegex(body, r"(?i)after a successful `browser-open`, set `idea_session`")

    def test_runtime_home_fallback_is_documented(self):
        """SKILLS-168: the third runtime road and its reason value, and agents never improvise a folder."""
        commands = flat(COMMANDS)
        self.assertRegex(commands, r"(?i)`\.glitch-idea` folder directly in that home.{0,40}created 0700.{0,160}never re-moded.{0,20}reason `home_state_not_private`")
        self.assertRegex(flat(SKILL), r"(?i)reports `runtime_root_fallback`; use the folder it reports and never make a runtime folder of your own")

    def test_terminal_fills_reset_the_idle_clock(self):
        for text in (SKILL, COMMANDS):
            body = flat(text)
            self.assertRegex(body, r"(?i)saves, pairing.{0,80}still here.{0,40}pings.{0,80}(and )?the connected agent's accepted fills.{0,60}reset")
            self.assertRegex(body, r"(?i)empty waits do not")

    def test_prototype_skill_is_identified_by_origin(self):
        body = flat(section(SKILL, "Visualize"))
        self.assertRegex(body, r"identify it by its origin.{0,200}mattpocock/skills.{0,80}skills/engineering/prototype.{0,40}MIT.{0,120}under any installed name.{0,120}different skill.{0,40}called `prototype` is not it")
        self.assertRegex(flat(COMMANDS), r"identified by its origin.{0,200}under any installed name")

    def test_visualize_skip_sends_no_request(self):
        body = flat(section(SKILL, "Visualize"))
        self.assertRegex(body, r"(?i)skip.{0,80}Claude Design import.{0,60}sends the terminal no request.{0,200}next request.{0,200}read your events before telling the operator anything about Visualize")

class MovedIdeaTextTests(unittest.TestCase):
    def test_both_workspace_flags_and_deliver_are_documented(self):
        for text in (SKILL, COMMANDS):
            body = flat(text)
            self.assertIn("--workspace-name", body)
            self.assertIn("--workspace-path", body)
            self.assertIn("deliver", body)
            self.assertIn("`idea_moved`", body)
        self.assertRegex(flat(SKILL), r"both `--workspace-name NAME` and `--workspace-path /absolute/folder`.{0,40}both or neither")
        self.assertRegex(flat(COMMANDS), r"given together or not at all")

    def test_moved_ideas_are_read_only(self):
        for text in (SKILL, COMMANDS):
            body = flat(text)
            self.assertRegex(body, r"(?i)moved or delivered idea.{0,60}(read-only|answers `show` and `list`)")
            self.assertIn("500 characters", body)
        self.assertRegex(flat(SKILL), r"(?<![-\w])idea will refuse further edits")
        self.assertRegex(flat(COMMANDS), r"There is no un-deliver")

    def test_ready_first_pairing_code(self):
        for text in (SKILL, COMMANDS):
            body = flat(text)
            self.assertRegex(body, r"(?i)ready to type a code\?.{0,200}only on (the|their) yes.{0,120}same (message|breath)")
            self.assertRegex(body, r"(?i)before a typed code is (ever )?issued.{0,160}`session-open --resume[ `<b]")
        self.assertRegex(flat(SKILL), r"(?i)expired when the code travels through a prompt first")

    def test_loop_restarts_on_delivery(self):
        for text in (SKILL, COMMANDS):
            body = flat(text)
            self.assertRegex(body, r"(?i)on delivery.{0,160}restart the (events )?loop at once.{0,120}same turn.{0,80}composing")
            self.assertRegex(body, r"(?i)`request_cancelled` on a fill.{0,160}moved on.{0,160}next request from the loop's file.{0,80}never resume the session")
            self.assertRegex(body, r"(?i)start (that|the) loop within the first call after `session-open`.{0,80}never minutes later.{0,80}`agent_unavailable` right after `session-open` means the loop started too late")



class ImportIdeaTextTests(unittest.TestCase):
    def test_commands_document_the_import_road(self):
        text = flat(section(COMMANDS, "Bringing an idea in from another store"))
        for needed in ("import-idea --from", "--dry-run", "preview", "id_clash", "repeated", "import_unsupported",
                       "import_hash_mismatch", "same_store", "untouched"):
            self.assertIn(needed, text)

    def test_skill_points_at_the_section(self):
        self.assertIn("Bringing an idea in from another store", SKILL)


class RemoveIdeaTextTests(unittest.TestCase):
    def test_commands_document_the_removal_road(self):
        text = flat(section(COMMANDS, "Removing an idea"))
        for needed in ("remove-idea --idea", "--confirm", "preview", "writes nothing", "history/removed/", "tombstone",
                       "not_found", "idea_moved", "idea_delivered", "unsupported_idea_version", "idea_in_use", "doctor"):
            self.assertIn(needed, text)

    def test_skill_asks_for_the_explicit_yes_and_points_at_the_section(self):
        body = flat(SKILL)
        self.assertRegex(body, r"`remove-idea` is always previewed first.{0,60}`--confirm` only on the operator's explicit yes")
        self.assertIn("Removing an idea", SKILL)

class ReadinessRetryTextTests(unittest.TestCase):
    def test_skill_explains_service_readiness_timeout_after_the_own_spawn_wait(self):
        body = flat(SKILL)
        self.assertRegex(body, r"waits up to 30 seconds for a service it started itself.{0,200}`service_readiness_timeout`.{0,60}did not come up")
        self.assertNotRegex(body, r"`service_readiness_timeout`.{0,300}once more")


class SkillNameTests(unittest.TestCase):
    """The skill is named idea: the name a person reads or types, never the old glitch-idea."""

    def test_frontmatter_name_is_idea(self):
        match = re.match(r"---\n(.*?)\n---\n", SKILL, re.S)
        self.assertTrue(match)
        self.assertRegex(match.group(1), r"(?m)^name: idea$")

    def test_first_heading_is_idea(self):
        headings = [line for line in SKILL.splitlines() if line.startswith("# ")]
        self.assertEqual(headings[0], "# Idea")

    def test_native_invocations_are_idea(self):
        self.assertRegex(SKILL, r"(?<![\w-])/idea(?![\w-])")
        self.assertRegex(SKILL, r"\$idea(?![\w-])")

    def test_no_old_invocation_remains(self):
        self.assertNotIn("/glitch-idea", SKILL)
        self.assertNotIn("$glitch-idea", SKILL)

    def test_agent_card_and_capability_use_idea(self):
        card = (ROOT / "idea" / "agents" / "openai.yaml").read_text()
        self.assertIn('display_name: "Idea"', card)
        self.assertIn("$idea", card)
        self.assertNotIn("glitch-idea", card)
        capability = json.loads((ROOT / "capability.json").read_text())
        self.assertEqual(capability["name"], "idea")


class MethodLeadPromptTextTests(unittest.TestCase):
    """SKILLS-490: the planning prompt leads with the method skill, recorded once with record-method."""

    def test_methods_guide_names_each_method_skill_and_its_documents(self):
        for method, entry in domain.METHOD_STAGES.items():
            with self.subTest(method=method):
                self.assertIn("/" + entry["skill"], METHODS)
                self.assertIn("$" + entry["skill"], METHODS)
                for name, _sections in entry["docs"]:
                    self.assertIn(name, METHODS)

    def test_methods_guide_says_full_plan_up_front_has_no_documents(self):
        self.assertIn("writes no method documents", METHODS)
        self.assertIn("`bounded-plan`", METHODS)

    def test_commands_document_method_dir_and_record_method(self):
        for verb in ("method-dir", "record-method"):
            self.assertIn(verb, COMMANDS)
        self.assertIn("method-dir idea_ID", COMMANDS)
        self.assertIn("record-method idea_ID --dir", COMMANDS)
        for code in ("no_method_stage", "method_docs_incomplete", "method_path_refused",
                     "method_capacity", "no_handoff"):
            self.assertIn("`%s`" % code, COMMANDS)
        self.assertIn("`next.claude`", COMMANDS)
        self.assertIn("`next.codex`", COMMANDS)
        self.assertIn("repeated", COMMANDS)

    def test_commands_document_the_method_stage_advisory(self):
        self.assertIn("method_stage_missing", COMMANDS)
        self.assertRegex(flat(COMMANDS), r"present only when non-empty.{0,60}never fails")

    def test_commands_say_the_method_block_falls_back_only_without_stages(self):
        self.assertRegex(flat(COMMANDS), r"at the size limit the `## Method` block is never dropped for it.{0,60}capacity error")

    def test_skill_says_method_prompts_come_from_the_browser_route(self):
        body = flat(SKILL)
        self.assertRegex(body, r"method idea's prompt starts with its first stage's method skill")
        self.assertIn("Generate and Copy", SKILL)
        self.assertIn("only road", SKILL)
        for entry in domain.METHOD_STAGES.values():
            self.assertIn("/" + entry["skill"], SKILL)
        self.assertIn("Full Plan Up Front with no staged item still starts `/glitch-plan`", SKILL)

    def test_skill_says_method_ideas_are_never_planned_from_the_cli_trace(self):
        self.assertRegex(flat(SKILL), r"returns the trace only.{0,80}never planned from the CLI trace alone")
        self.assertRegex(flat(COMMANDS), r"trace only: never plan a method idea from that trace alone")


if __name__ == "__main__":
    unittest.main()
