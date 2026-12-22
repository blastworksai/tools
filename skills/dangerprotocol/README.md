# DANGER PROTOCOL

**A prompt to sanity-check a GitHub repo before you run it.**

## ⚠️ Read this first. Seriously.

This is not a condom.
It's a quick look under the hood, nothing more.
You can still get F***** in the a**.
No guarantees, no warranty, and no liability on my side if you install something nasty after it said "looks fine".

## Why

Every day there's a new reel hyping some "free open-source X" or "10x your Claude GitHub Repo".
Before I even consider stealing, erm, harvesting something or installing anything, I point my Glitch at the repo and make it look for dodgy scripts, spyware and hidden payloads first.
This is the prompt I use: [`SKILL.md`](SKILL.md).

## How to use it

**Glitch or Claude Code:** give it [`SKILL.md`](SKILL.md) and tell it to make it into a skill, then ask it to make a reflex that invokes it whenever you say the phrase **DANGER PROTOCOL**.
I thought it sounded cool.

**Any other agent (Codex, Cursor, whatever):**

1. Open your coding agent or harness in an **empty** folder inside a VM or container.
2. Paste these two lines, fill in the `<...>` bits, then paste the whole of [`SKILL.md`](SKILL.md) under them:

   ```
   DANGER PROTOCOL check.
   Do a hostile-code review of this repo: <REPO_URL>
   What I'm worried about: <e.g. "I saw it hyped on Instagram, want to know if it's spyware or has dodgy install scripts">
   ```

3. Read the verdict, and especially the "what this could not prove" part.

## I would still read this

- Run this in a throwaway VM or container, not on the machine with your passwords, SSH keys and crypto.
- Keep your agent's permission prompts ON. No `--yolo`, no `--dangerously-skip-permissions`. [And you know I'm all about that yolo life]
- Don't open the repo in your editor in "trusted" mode. Workspace tasks and settings can run code.
- If you're about to give the thing your API keys, your accounts or your money: get a human who knows security to look.

## The small print

I know you won't read this. But it's context.

- **It reads the source, not the installer.** The .exe or .dmg you download from their website doesn't have to be built from the code on GitHub. This check says nothing about that file.
- **"No findings" doesn't mean "safe".** AI misses things and sometimes makes things up. Good malware is written to get past exactly this kind of read. Your AI is lazy: it doesn't necessarily read every single line of code, even if you ask nicely.
- **It's a snapshot.** The next update can change everything.
- **Dependencies only get a skim.** A big project pulls in hundreds of packages, and nobody is reading all of them.
- **Your agent is exposed too.** A hostile repo can hide instructions aimed at the AI reading it (prompt injection). That's why the prompt treats everything in the repo as data, and why step 1 clones it so that neither git nor a symlink can reach outside the quarantine.

(Do you think I opened enough umbrellas?)
