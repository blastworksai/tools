"""Contract drift across the method stage table and the three method skills.

For every METHOD_STAGES entry the matching methods/<skill>/SKILL.md exists,
its frontmatter name equals the folder, it names every required document and
section the checker accepts, and agents/openai.yaml parses with a
default_prompt naming $<skill>. methods/ holds exactly the three skill
folders, and the coordinator paragraph is identical across the three files.
"""
from pathlib import Path
import sys
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'idea/scripts'))
import idea_domain as domain

METHODS = ROOT / 'methods'


def frontmatter_name(text):
    lines = text.splitlines()
    assert lines[0] == '---', 'missing frontmatter opener'
    fields = {}
    for line in lines[1:]:
        if line == '---':
            break
        key, _, value = line.partition(':')
        fields[key.strip()] = value.strip()
    else:
        raise AssertionError('missing frontmatter closer')
    return fields


def coordinator(text):
    """The body between the Coordinator heading and the next section heading."""
    marker = '## Coordinator'
    start = text.index(marker) + len(marker)
    rest = text[start:]
    end = rest.index('\n## ')
    return rest[:end].strip()


class MethodSkillsAgree(unittest.TestCase):
    def test_methods_holds_exactly_the_three_skills(self):
        self.assertEqual(sorted(p.name for p in METHODS.iterdir() if p.is_dir()),
                         sorted(entry['skill'] for entry in domain.METHOD_STAGES.values()))

    def test_every_stage_has_its_skill(self):
        for method, entry in domain.METHOD_STAGES.items():
            skill = entry['skill']
            path = METHODS / skill / 'SKILL.md'
            self.assertTrue(path.is_file(), 'missing SKILL.md for ' + method)
            text = path.read_text(encoding='utf-8')
            self.assertLessEqual(len(text.splitlines()), 120, skill + ' SKILL.md too long')
            self.assertEqual(frontmatter_name(text)['name'], skill)
            self.assertIn('license: MIT', text)
            for name, required in entry['docs']:
                self.assertIn(name, text, skill + ' never names ' + name)
                if required == ('story-sections',):
                    self.assertIn('Story <n>:', text, skill + ' never names the story sections')
                    self.assertIn('Acceptance:', text, skill + ' never names Acceptance:')
                else:
                    for section in required:
                        self.assertIn(section, text, skill + ' never names ' + section)

    def test_every_skill_names_a_parseable_agent_prompt(self):
        for entry in domain.METHOD_STAGES.values():
            skill = entry['skill']
            path = METHODS / skill / 'agents/openai.yaml'
            self.assertTrue(path.is_file(), 'missing openai.yaml for ' + skill)
            with path.open(encoding='utf-8') as handle:
                parsed = yaml.safe_load(handle)
            self.assertIn('$' + skill, parsed['interface']['default_prompt'])

    def test_coordinator_paragraph_is_identical(self):
        bodies = set()
        for entry in domain.METHOD_STAGES.values():
            text = (METHODS / entry['skill'] / 'SKILL.md').read_text(encoding='utf-8')
            bodies.add(coordinator(text))
        self.assertEqual(len(bodies), 1)

    def test_renderer_names_each_method_skill_and_its_documents(self):
        import test_method_lead_prompt as lead
        for method, entry in domain.METHOD_STAGES.items():
            skill = entry['skill']
            with self.subTest(method=method):
                prompt, _ = lead.prompt_for(method)
                self.assertEqual(prompt.splitlines()[0], '/' + skill)
                section = prompt.split('## Method stages\n', 1)[1].split('\n## Planning source', 1)[0]
                self.assertIn('/' + skill, section)
                self.assertIn('$' + skill, section)
                for name, _required in entry['docs']:
                    self.assertIn(name, section, skill + ' stage never names ' + name)

    def test_bounded_plan_without_staged_items_has_no_method_stages(self):
        import test_method_lead_prompt as lead
        prompt, _ = lead.prompt_for('bounded-plan')
        self.assertTrue(prompt.startswith('/glitch-plan\n'))
        self.assertNotIn('## Method stages', prompt)

    def test_item_stage_empty_exploration_fields_are_asked(self):
        phrase = "ask the operator for it in the stage's structured question instead"
        for skill in ('idea-experiment', 'idea-fixed-budget'):
            with self.subTest(skill=skill):
                text = (METHODS / skill / 'SKILL.md').read_text(encoding='utf-8')
                self.assertIn(phrase, text, skill + ' never states the empty-field rule')

    def test_bmad_stories_never_hold_an_item_stage(self):
        text = (METHODS / 'idea-bmad' / 'SKILL.md').read_text(encoding='utf-8')
        self.assertIn('is not a story here', text)
        self.assertIn('no story depends on it or waits for it', text)
        self.assertIn('never write a document before its question is answered', text)


if __name__ == '__main__':
    unittest.main()
