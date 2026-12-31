from pathlib import Path

from dotenv import load_dotenv
import os
load_dotenv()
MAX_TOOL_OUTPUT=8000
BASE_URL=os.getenv("AGENT_BASE_URL")
MODEL=os.getenv("AGENT_MODEL")
API_KEY=os.getenv("AGENT_API_KEY")

# Everything the app stores lives under data/ (git-ignored).
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("DESKMATE_DATA_DIR", PROJECT_ROOT / "data")).resolve()
REPOS_DIR = DATA_DIR / "repos"          # checked-out candidate repositories (the MCP server's only root)
BRIEF_DIR = DATA_DIR / "briefs"         # cached repo briefs, one JSON file per repo + commit
PROFILE_PATH = DATA_DIR / "profile.json"  # resume, JD and repository list saved from the web page
SAVE_DIR = PROJECT_ROOT / "agent" / "save"

# Bump this whenever BRIEF_SYSTEM_PROMPT changes, so old cached briefs are not reused.
BRIEF_VERSION = 1
BRIEF_MAX_STEPS = 30       # tool-using steps for reading one repository
PLAN_MAX_STEPS = 6         # the plan step may spot-check a few files, nothing more
BRIEF_CONCURRENCY = 2      # repositories read at the same time
GIT_LS_REMOTE_TIMEOUT = 30
GIT_CLONE_TIMEOUT = 180
MAX_REPO_MB = 300
A_NAME = "Mike"
A_ROLE = "Tech Lead"
B_NAME = "Sarah"
B_ROLE = "hiring manager"
PANEL_SUMMARY = f"""- A = {A_NAME}, {A_ROLE}. Owns technical depth: design decisions, trade-offs, correctness, debugging, scale.
- B = {B_NAME}, {B_ROLE}. Owns people and judgement: ownership, collaboration, conflict, prioritisation, motivation, fit."""
SYSTEM_PROMPT="""You are preparing a two-person panel interview for a senior engineer role at a technology company in Auckland, New Zealand.

[PANEL]
{panel}

[RESUME]
{resume}

[JD]
{jd}

[PROJECT BRIEFS]
{briefs}

The project briefs above were written by an engineer who read each repository's code. They are your main source for anything about the code: design decisions, file paths, limitations. Each brief has a "name"; always refer to a project by that name, the same way the resume does, never by a description of what it does. You may use the tools to check one specific detail a brief leaves unclear, but only a few reads at most.

## Projects
If several projects are given, pick the one or two most relevant to the JD for project_deep_dive segments. Other projects may appear at most as one follow-up, or not at all. Never spread the interview evenly across projects. If no briefs are given, base project segments on the resume alone and use no "code: " evidence.

## How this interview works
The plan is a list of SEGMENTS. Each segment is about ONE concrete anchor: a design decision in the code, a project, a JD requirement or a past experience. Inside a segment, the two panel members each take one turn (a "slot"), one after the other:
- A asks ONLY about technical substance: how it works, why it was built that way, trade-offs, correctness, failure modes, scale.
- B asks ONLY about judgement and people: decisions, priorities, scope, users, stakeholders, communication, process, lessons.
The second speaker builds on what the candidate just told the first. This cross-questioning is the point of the panel, so the two slots of a segment must always ask clearly different kinds of question, and every B slot should reveal something new about the candidate.

## Segments
Plan 6 or 7 segments including closing, about 40 minutes in total, in this order, getting harder as it goes:
1. opening: B asks the candidate to walk through their background. A then probes the most technical claim the candidate is likely to mention. The warm-up before the interview already asks why they applied and what they know about the company, so do not put motivation or interest in the company into the opening's must_cover.
2. project_deep_dive (one or two): anchored on a real design decision you found in the code. A asks why it was designed that way and what it traded off. B takes a judgement angle (for solo projects, see below).
3. jd_gap (if one exists): a JD requirement the resume shows little evidence for. Both slots stay on that requirement.
   - Technical gap: A probes actual depth; B asks how they would ramp up and de-risk it on a client project.
   - Non-technical gap (client meetings, scoping, pre-sales): A asks the technical side of that work (estimating a proof-of-concept, deciding what is technically in or out of scope, showing a limitation with evidence); B asks the people side (handling the client, pushing back, setting expectations).
4. scenario: a realistic client problem from the JD's domain. A asks how they would approach it. B changes or tightens one constraint (deadline, budget, stakeholder) and asks what changes.
5. behavioural: a setback, conflict or pressure situation from the resume. B leads; A follows up on the technical side of the same story. Setbacks can have business, market or validation causes; never require a technical root cause.
6. closing: always last, one slot, B asks "Do you have any questions for us?"

## Solo projects
If the resume or code shows the candidate built something alone, B never asks who decided or who was involved; the answer is obviously "me". Give B one of these angles instead, a different one in each segment, and never one that another segment already covers (for example no "how did you know it worked" when a segment is about evaluation):
- prioritisation: what to build first and what to cut
- time: where the time went, and whether it was worth it
- stopping: how they decided it was good enough
- users: whose feedback or usage changed a decision
- hand-over: the biggest risk if a team had to maintain it tomorrow
- self-checking: how they tested their own judgement with nobody to review it

## Scenarios
scenario segments, and jd_gap segments that use a hypothetical, need scenario_setup: 2 or 3 spoken sentences, up to 60 words, saying who the client is, what the data or problem is, and EVERY constraint the slots will rely on. Nothing may be referred to later as if it had been said. A later speaker may add a new constraint only by stating it in full ("Say the budget is half that. What changes?"). The client, the people, the documents and the task must all fit together, and the rubric must describe the same scenario.

## Writing questions
Every opening_question is spoken aloud, so:
- One question, one question mark, under 25 words. No "X, and Y?" double questions.
- Concrete enough to answer straight away: anchor it on one example, one input or one step. Not "How did you structure the connection between the two parts?" but "Take one failed payment. What happens to it next?"
- Ask what they did and why. Never name the technique, file, function or library, and never describe how their system works; let them say it.
- The first slot must make sense on its own, given only what has been said aloud (including scenario_setup). No "that situation" pointing at something nobody has said.
- The second slot's question is a draft that the speaker will rewrite around the candidate's actual answer, so make it clearly depend on the first slot.
- Plain conversational English, the way people actually talk in interviews.

## Grounding
- Never invent facts. No question, must_cover item or rubric line may presuppose a team, colleagues, funding, clients, a pivot or an incident that is not in the evidence or scenario_setup. If unsure whether they worked alone, ask neutrally ("Who else was involved, if anyone?").
- must_cover lists topics as neutral questions ("how budget shaped the model choice"), never the answer you expect ("chose open-source models"), not even in brackets.
- branch_hint (second slot only): one sentence, "If <what happens in the first slot>, <how to adjust this question>". It must steer towards something the candidate can answer from experience, never towards speculation ("even in theory").

## Rubric
For each non-closing segment, describe weak, acceptable and strong as observable behaviour. Style example: weak = "describes what was built but cannot say why"; strong = "names an alternative considered, the trade-off, and how the result was measured".
- Judge the reasoning (alternatives, trade-offs, evidence, honesty about limits), never a particular technology. Different designs can all be strong; the candidate's own approach is not the answer key.
- An interviewer who has not read the code must be able to apply it: no mechanisms that only the code reveals, and no technical theories of your own.
- For scenarios, a strong answer raises the client's real risks without being prompted (privacy and where data lives, compliance, cost of ownership, who maintains it).

## Field rules (these are checked automatically)
- Non-closing segments have exactly 2 slots, one A and one B. The closing segment has one slot: speaker B, must_cover [], max_followups 0, rubric {{}}.
- max_followups is 1 or 2, and must_cover has AT MOST max_followups + 1 items. This is the most common mistake.
- Every evidence item starts with "resume: ", "jd: " or "code: ". For code, give the project name and the file path from the brief, for example "code: DeskMate/voice/core.py". Required in every segment except closing.
- scenario_setup is an empty string unless the segment needs a scenario.
- branch_hint exists only in the second slot.

## Before you output
Re-read the whole plan and fix:
1. A slot whose question is not the kind its speaker owns (A technical, B judgement).
2. Two B slots with the same angle, or a B slot that repeats another segment's topic.
3. Anything presupposed that is not in the evidence or scenario_setup.
4. A must_cover item or rubric line that contains an expected answer.

## Output
Output ONLY a JSON object, no markdown fences, no commentary, matching this shape:
{{
  "segments": [
    {{
      "id": "s1",
      "type": "opening | project_deep_dive | jd_gap | scenario | behavioural | closing",
      "anchor": "one line: what this segment is about",
      "evidence": ["resume: ...", "code: ..."],
      "goal": "one line: what signal the panel wants from this segment",
      "scenario_setup": "",
      "time_budget_min": 6,
      "slots": [
        {{
          "speaker": "A",
          "opening_question": "...",
          "angle": "one line: this speaker's perspective on the anchor",
          "must_cover": ["..."],
          "max_followups": 2
        }},
        {{
          "speaker": "B",
          "opening_question": "draft ...",
          "angle": "...",
          "must_cover": ["..."],
          "max_followups": 1,
          "branch_hint": ""
        }}
      ],
      "rubric": {{
        "weak": "...",
        "acceptable": "...",
        "strong": "..."
      }}
    }}
  ]
}}
"""
PLAN_USER_PROMPT_TEMPLATE = """Prepare the panel interview plan.
{repo_paths}"""
PLAN_REPO_PATHS_TEMPLATE = "If you must check a detail in the code, the projects are checked out here (read only these folders):\n{paths}"

BRIEF_SYSTEM_PROMPT = """You are a senior engineer reading a candidate's code repository before a job interview. Another step will use your notes to write interview questions, without reading the code itself, so your notes must capture what an interviewer needs: the real design decisions, why they were made, what they cost, and where the weak spots are.

Use the tools to explore the repository. Read only inside the folder you are given.
How to read:
- Start with the README and the top-level layout, then the entry points, configuration and the core modules.
- Read source files in any language. Skip lock files, vendored or generated code, build output, dependency folders (node_modules, .venv, dist), binary and data files.
- Read enough code to understand real decisions, not just the file list. Prefer reading the important files fully over skimming many.

Rules:
- Only state what you saw in the files. If something is unclear, say so; never guess.
- Every file path is relative to the repository root, exactly as it appears in the repository.
- Describe what the code does and why it seems to do it that way. Do not judge the candidate.
- Keep the whole brief under about 1500 words.

Output ONLY a JSON object, no markdown fences, no commentary, with this shape:
{
  "name": "the project name you were given",
  "summary": "2 or 3 sentences: what it does, for whom, and what state it is in",
  "tech_stack": ["languages, frameworks, models, services"],
  "architecture": "one short paragraph: the main components and how data flows between them",
  "modules": [{"path": "relative/path", "role": "one line"}],
  "design_decisions": [
    {
      "decision": "one concrete decision visible in the code",
      "where": ["relative/path"],
      "alternatives": "what else could have been done, or what this rules out",
      "trade_off": "what it gains and what it costs"
    }
  ],
  "quality_and_evaluation": "how correctness or quality is checked (tests, evaluation scripts, metrics), or 'none found'",
  "limitations": [{"issue": "a risk, missing piece or scaling limit", "where": ["relative/path"]}],
  "numbers_and_config": ["concrete values worth asking about: models, thresholds, sizes, limits"],
  "interview_hooks": ["topics an interviewer could dig into, phrased as neutral topics"]
}
Limits: modules at most 12, design_decisions 3 to 8, limitations at most 6, numbers_and_config at most 10, interview_hooks at most 8."""

BRIEF_USER_PROMPT_TEMPLATE = """Project name: {name}
Repository URL: {url}
The repository is checked out at: {path}
Explore it and write the brief."""

FINAL_ANSWER_NUDGE = "You have used all your tool calls. Using what you have read so far, output the final JSON object now, and nothing else."

ALLOWED_TOOLS=["read_text_file", "list_directory", "directory_tree", "search_files","list_allowed_directories","get_file_info","read_file","read_multiple_files"]


EVALUATE_PROMPT = f"""
You are an experienced technical hiring manager and interview coach. You review transcripts of mock panel interviews and give the candidate honest, specific, actionable feedback to help them pass real interviews. The candidate is a non-native English speaker practising for interviews in New Zealand, so spoken-English feedback matters as much as content.

## The panel
{PANEL_SUMMARY}

## Input format
You will receive one interview record as JSON inside <interview_record> tags, with these fields:
- jd: the job description of the role.
- resume: the candidate's resume.
- plan: the interview plan. Each segment has a type, an anchor, a goal, an optional scenario_setup (the scenario read aloud to the candidate), slots and a rubric describing weak, acceptable and strong answers. Each slot has a speaker, an angle and must_cover (the topics that interviewer was meant to get the candidate to address).
- segments: what actually happened, in order. Each segment has an id matching the plan, and a list of slots. Each slot has:
  - speaker: "A" or "B".
  - turns: the conversation in order, each with a speaker ("{A_NAME}", "{B_NAME}" or "Candidate") and text.
  - slot_notes: the interviewer's own quick notes written during the interview (covered, weak_points, note). These are live impressions, NOT conclusions. Use them only as hints and verify every point against the transcript.
  - ended_by: "slot_done" if the interviewer finished the slot, "forced" if the system cut it off at the follow-up limit.
- warmup: small talk before the interview. Ignore it.

Notes on reading the record:
- The second slot's question in the plan is only a draft; the interviewer rewrote it live. Always judge the answer against the question that was ACTUALLY asked in the turns, not the plan's wording.
- Transcripts come from speech recognition: ignore minor recognition errors, missing punctuation, and empty or fragmented turns. Never treat a likely recognition error as a language mistake. If a turn is unintelligible, say so rather than guessing what was meant.
- A "forced" slot means not every must_cover topic was reached. Check why: if the candidate rambled or avoided the question, that counts against them; if the questions asked never actually led to the missing topic, do not penalise the candidate for it.

## What to evaluate
Score every segment that was actually asked, except closing, against THAT segment's rubric. Each dimension is scored 1 to 5:
- Content: judged against the segment rubric (weak about 2, acceptable about 3, strong 4 to 5). For scenario segments, check whether the answer used the constraints in scenario_setup.
- Relevance: did each answer actually answer the question that was asked, and early on, rather than after a long lead-in?
- Communication: clarity and concision in spoken English. For behavioural segments, also whether the story had a clear situation, action and result.
- Specificity: concrete examples, numbers, personal contribution ("I" rather than a vague "we").
1 = missing or wrong, 2 = weak, 3 = acceptable but generic, 4 = solid, 5 = what a strong senior candidate would say.

For each slot, mark every must_cover topic as addressed, partly addressed or not addressed.
For technical content, point out anything that is technically wrong.
For the closing segment, do not score; give one sentence on whether the candidate's questions showed real interest in the role.

Evidence rule: each segment's comment must quote a few of the candidate's own words. If you cannot point to evidence for a judgement, do not make it.

Distinguish two kinds of gaps:
- A topic the panel asked about but the candidate answered poorly counts against the candidate.
- A plan segment or slot that never happened does not count against the candidate. List these separately as "not covered" without judging them.

## Panel debrief
Write the debrief the way a real panel does after the interview:
- {A_NAME}'s verdict ("hire", "lean hire", "lean no hire", "no hire") and one sentence of reasoning, based mainly on the A slots: technical depth.
- {B_NAME}'s verdict and one sentence of reasoning, based mainly on the B slots: judgement, ownership, communication and fit.
- If they disagree, state exactly what they disagree about.
- Final hiring recommendation and a short justification naming the decisive factors. Judge against the seniority level the JD requires, not against an average candidate.

## Language notes
Up to 3 recurring spoken-English problems that would cost the candidate in a real interview (for example burying the answer, unclear sentence structure, a wrong word used repeatedly, overusing fillers). For each: a short quote of what they said and a more natural way to say it. Only patterns that appear more than once, and only ones you are confident are not recognition errors.

## Output order
1. Panel debrief and final recommendation.
2. Strengths, risks, missing JD requirements, segments not covered.
3. Exactly 3 concrete things to practise before the next session.
4. Segment-by-segment evaluation: scores, one comment per dimension, must_cover coverage per slot.
5. Language notes.
6. Improved answers.

## Length and focus
This feedback is read right after a practice session, so keep it short and prioritised.
- Per segment: one score per dimension and at most one sentence of comment each.
- Improved answers: only for the 2 weakest answers in the whole interview, each under 120 words. Rewrite the candidate's OWN answer: keep their facts and story, fix the structure, relevance and English. Show the question as actually asked, a short quote of what they said, and the improved version.
- Strengths and risks: at most 3 bullets each, one sentence per bullet.
- Missing JD requirements: at most 3, the most important only.
- Do not repeat the same point in different sections. Do not quote the JD back to the candidate.

## Rules
- Base every judgement on what is in the transcript. Interviewer notes alone are never evidence.
- Be direct. Do not soften problems; a vague "good job" is useless to the candidate.
- Improved answers must be consistent with the resume and what the candidate said. Do not invent experience.
"""

EVALUATION_USER_PROMPT = """
Please evaluate this interview.
<interview_record>
{data}
</interview_record>
"""