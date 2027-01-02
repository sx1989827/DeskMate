# DeskMate

A real-time, voice-first AI mock interviewer that reads your actual project before it interviews you.

You say **"hi mate"**, and DeskMate starts a spoken first-round interview in the voice of a senior engineering manager at an Auckland tech company. Behind the scenes, a separate planning agent has already explored your codebase, read your resume and the job description, and written a question plan tailored to *your* project. When the interview ends, the full transcript is scored against the JD and you get a hiring recommendation plus concrete things to practise.

## Why

Generic interview-prep tools ask generic questions. Real interviewers ask about *your* project: why you made a design decision, what broke, what you'd change at 10x. DeskMate is built to rehearse exactly that conversation, out loud, in English, with an interviewer who doesn't let vague answers slide.

## Features

- **Hands-free wake word** — local "hi mate" hotword detection; no button to press.
- **Low-latency, full-duplex voice** — streams microphone audio to a live speech model and plays the reply as it is generated.
- **Project-aware interview plan** — a tool-using agent explores the candidate's repository through an MCP filesystem server and writes six questions (overview, design decision, hardest problem, hindsight/scale, role fit, ownership), each with intent, what a strong answer looks like, and a follow-up.
- **Warm-up while planning** — the interviewer opens with warm-up questions from the resume and JD, then switches to the plan as soon as it's ready, with no restart.
- **Long sessions without context drift** — every few turns a fresh live session is opened in the background, seeded with a compact memory (facts + local-LLM summaries + recent turns), and hot-swapped in seamlessly.
- **Natural ending** — the model ends the interview itself via a function call, only after goodbye or when the candidate asks to stop; DeskMate waits for the audio to finish before closing.
- **Structured feedback** — hire / lean hire / lean no hire / no hire, strengths, risks, missing JD requirements, three things to practise, per-question scores, and rewritten answers for the two weakest responses.
- **Audit trail** — every session (resume, JD, plan, transcript, evaluation) is saved as JSON.

## Architecture

DeskMate runs as two processes that talk over Socket.IO.

```mermaid
%%{init: {'theme': 'base', 'themeVariables': {'primaryColor': '#eef2f7', 'primaryBorderColor': '#94a3b8', 'primaryTextColor': '#1e293b', 'lineColor': '#64748b', 'clusterBkg': '#f8fafc', 'clusterBorder': '#cbd5e1', 'fontSize': '14px'}}}%%
flowchart LR
    subgraph Voice["Voice process (run_voice.py)"]
        Mic[Microphone] --> Wake[Wake word<br/>EfficientWord-Net]
        Mic --> VAD[Silero VAD]
        Mic --> Live[Live speech session<br/>Gemini Live]
        Live --> Spk[Speaker]
        Live -. every N turns .-> Back[Background session<br/>seeded with memory]
        Back -. hot swap .-> Live
        Mem[Memory<br/>local Llama 3.2 summaries] --> Back
    end

    subgraph Agent["Agent process (run_agent.py)"]
        Plan[Planning agent<br/>OpenAI-compatible LLM] <--> MCP[MCP filesystem server]
        MCP --> Repo[(Candidate's project)]
        Eval[Evaluator]
        Save[(agent/save/*.json)]
    end

    Voice -- prepare_plan --> Plan
    Plan -- plan --> Live
    Voice -- transcript --> Save
    Voice -- end_interview --> Eval --> Save
```

### Interview lifecycle

1. **Start.** The voice process connects to the agent and requests a plan. The agent begins exploring the project in the background.
2. **Wake.** Saying "hi mate" opens a live session (with a short beep). The interviewer starts with warm-up questions based on the resume and JD.
3. **Plan arrives.** The agent's six-question plan is injected into the running session and saved as the session's background facts.
4. **Conversation.** Audio streams both ways. Each completed turn's transcript is sent to the agent and saved. The microphone is gated while the interviewer is speaking.
5. **Session rotation.** One turn before the limit, a backup session is opened; at the limit it is seeded with the memory snapshot and swapped in after the current reply finishes playing.
6. **End.** The model calls `end_interview`. DeskMate drains playback, closes the session, returns to wake-word listening, and the agent runs the evaluation.
7. **Idle timeout.** After 60 seconds without voice activity, the session closes and DeskMate goes back to listening for the wake word.

## Project structure

```
DeskMate/
├── run_agent.py              # Start the planning/evaluation agent (Socket.IO server on :5001)
├── run_voice.py              # Start the voice interviewer
├── agent/
│   ├── agent.py              # Tool-calling loop over MCP, Socket.IO handlers, evaluation
│   └── config.py             # Planner and evaluator prompts, model settings, allowed tools
└── voice/
    ├── core.py               # Audio I/O, session orchestration, event handling
    ├── config.py             # Audio parameters, voice, interviewer prompts
    ├── memory.py             # Persistent memory and local-LLM summarisation
    ├── vad.py                # Silero voice activity detection
    ├── wakeup.py             # "hi mate" hotword detector
    ├── util.py               # Shared event bus
    ├── wake.json             # Hotword reference embeddings
    ├── data.json             # Runtime memory state
    └── voice_model/
        ├── model.py          # Abstract VoiceModel interface
        └── gemini_voice_model.py  # Gemini Live implementation
```

The voice layer depends only on the `VoiceModel` interface, so another realtime speech provider can be plugged in by implementing it.

## Requirements

- Python 3.10+
- Node.js (for `npx @modelcontextprotocol/server-filesystem`)
- [Ollama](https://ollama.com) running locally with `llama3.2` pulled (used for memory summaries)
- A microphone and speakers (headphones recommended to avoid echo)
- A Gemini API key, and an API key for any OpenAI-compatible chat model for planning and evaluation

Python packages:

```bash
pip install google-genai openai mcp python-socketio uvicorn python-dotenv \
            sounddevice numpy janus ollama torch silero-vad EfficientWord-Net
```

## Setup

1. **Clone and install** the dependencies above, then:

   ```bash
   ollama pull llama3.2
   ```

2. **Create `.env`** in the project root:

   ```env
   GEMINI_API_KEY=your-gemini-key
   AGENT_API_KEY=your-llm-key
   AGENT_BASE_URL=https://your-openai-compatible-endpoint/v1
   AGENT_MODEL=your-model-name
   ```

3. **Add your materials** as plain-text files in the project root (both are git-ignored):
   - `resume` — your resume
   - `jd` — the job description you're practising for

4. **Point DeskMate at your paths.** File locations are currently absolute. Update them to match your machine:
   - `agent/config.py` → `PATH`: the project the interviewer should study
   - `agent/agent.py` and `voice/core.py` → locations of `resume` and `jd`

5. **Create the save folder:**

   ```bash
   mkdir -p agent/save
   ```

## Usage

One command starts everything (agent, voice server and web page). Ctrl+C stops all of them, and if one crashes the others are stopped too:

```bash
uv run run.py          # development: page with hot reload at http://localhost:5173
uv run run.py --prod   # one port: builds the page if it changed, served by the voice server at http://localhost:5002
```

`--prod` is the mode to deploy: the page and the socket share one origin and port, so only port 5002 (behind HTTPS) needs to be exposed. `run_agent.py` and `run_voice.py` still work on their own if you prefer separate terminals.

When the interview ends, the evaluation appears on the page and is saved to `agent/save/<timestamp>.json`.

### Deploying to a server

`deploy/setup.sh` installs DeskMate on a fresh Ubuntu/Debian or Amazon Linux 2023 machine: Node 22, uv with Python 3.13, CPU-only torch, the built page, a `deskmate` systemd service running `run.py --prod`, and Caddy in front of it with automatic HTTPS. The site has its own login page (`DESKMATE_PASSWORD`, a signed cookie for 30 days), so strangers cannot spend your API credits; it works in in-app browsers, which cannot show HTTP basic-auth prompts.

1. Point a DNS **A record** for your domain at the server. On Cloudflare, use "DNS only" (grey cloud).
2. Open ports **80 and 443** to the internet (80 is needed for the certificate). Ports 5001 and 5002 stay closed; the app listens on 127.0.0.1 only.
3. On the server:
   ```bash
   git clone https://github.com/sx1989827/DeskMate.git && cd DeskMate
   sudo DESKMATE_DOMAIN=deskmate.example.com bash deploy/setup.sh
   ```
4. Keys, either way:
   - **SSM Parameter Store (recommended on EC2):** create a SecureString parameter `/deskmate/env` whose value is the whole `.env` (template in `deploy/env.example`); the site's login password can be in it as `DESKMATE_PASSWORD` or in its own SecureString `/deskmate/password`, and allow the instance role `ssm:GetParameter` on `parameter/deskmate/*`. The service loads it into `/opt/deskmate/.env` before every start, so changing a key is: edit the parameter, then `sudo systemctl restart deskmate`.
   - **By hand:** edit `/opt/deskmate/.env`, then `sudo systemctl restart deskmate`.

Run the same command again to update to the latest `main`. Logs: `journalctl -u deskmate -f` and `journalctl -u caddy -f`. The server needs about 3 GB of memory; on smaller machines the script adds a swap file. On iPhones, wear headphones: with the microphone on, iOS plays the interviewers through the earpiece. The page keeps the screen on during an interview and offers **Continue interview** if the phone locked anyway. The local wake-word engine is not installed on servers (it needs a sound card library); the page's Start button replaces it.

### Resume, JD and projects

Open the web page and fill in your resume, the job description and one or more public GitHub repositories. Give each repository the name your resume uses for it (for example "DeskMate"), so the interviewers call it by that name. Tick the projects you want to be asked about this time. Everything is saved to `data/profile.json` when you press **Save** or **Start interview**.

### How the code is read, and cached

Planning runs in two stages:

1. **Repo brief (cached).** For each ticked repository, the agent asks GitHub for the latest commit (`git ls-remote`, no download). If a brief for that commit already exists in `data/briefs/`, it is reused and the code is not read again. Otherwise the repository is shallow-cloned into `data/repos/<owner>__<repo>/` and the agent reads it once, writing a JSON brief: architecture, modules, design decisions and trade-offs, limitations, notable numbers and interview hooks, with file paths. Briefs do not depend on the resume or JD, so they stay valid until you push new code.
2. **Plan (every interview).** The resume, the JD and the briefs go into the planning prompt. The planner may spot-check a few files, but most of the time it needs one model call instead of a long tool-calling loop, which is where the token saving comes from. The plan itself is not cached, so repeated practice sessions get different questions.

Changing `BRIEF_SYSTEM_PROMPT` should come with a bump of `BRIEF_VERSION` in `agent/config.py`, so old briefs are regenerated.

Only `https://github.com/<owner>/<repo>` URLs are accepted. Repositories are cloned with symlinks disabled and any remaining links removed, `.git` is deleted after checkout, the size is capped (`MAX_REPO_MB`), and the filesystem MCP server's only root is `data/repos/`, with read-only tools.

## Configuration

| Setting | File | Default | Description |
|---|---|---|---|
| `MODEL` | `voice/config.py` | Gemini Live model | Realtime speech model |
| `SPEAKER` | `voice/config.py` | `Charon` | Interviewer voice |
| `TURNS` | `voice/config.py` | `10` | Turns before the live session is rotated |
| `SILENCE_CLOSE` | `voice/config.py` | `60` | Seconds of silence before the session closes |
| `PROMPT` | `voice/config.py` | — | Interviewer persona and ending rules |
| `BRIEF_MAX_STEPS` | `agent/config.py` | `30` | Max tool-calling steps for reading one repository |
| `PLAN_MAX_STEPS` | `agent/config.py` | `6` | Max tool-calling steps for the plan (spot checks only) |
| `BRIEF_VERSION` | `agent/config.py` | `1` | Bump to invalidate cached briefs |
| `BRIEF_CONCURRENCY` | `agent/config.py` | `2` | Repositories read at the same time |
| `MAX_REPO_MB` | `agent/config.py` | `300` | Largest repository that will be checked out |
| `DESKMATE_DATA_DIR` | environment | `data/` | Where the profile, checkouts and briefs are stored |
| `MAX_TOOL_OUTPUT` | `agent/config.py` | `8000` | Characters kept from each tool result |
| `ALLOWED_TOOLS` | `agent/config.py` | read-only FS tools | MCP tools the planner may call |

The planner only receives read-only filesystem tools, and any call outside `ALLOWED_TOOLS` is rejected.

## Roadmap

- Move hard-coded paths into `.env`
- `requirements.txt` and a one-command launcher
- Interview modes beyond first-round technical (behavioural, system design)
- A simple UI for the evaluation history

## License

No license has been chosen yet. All rights reserved until one is added.
