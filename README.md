# Hearth voice backend

Hearth books one simulated home service per call. FastAPI handles session setup, transcript events, booking changes and confirmation. Audio travels directly between the browser and GPT-Live 1.1 over WebRTC. The server uses a sideband WebSocket and sends booking requests to the published Agentplace Luna agent over MCP.

[Published agent](https://4jl6aglueg2l.run.agentplace.io/) · [Browser app and recordings](https://github.com/Hanzzalaaa/hearth-voice-frontend) · [Test results](https://github.com/Hanzzalaaa/hearth-voice-frontend/tree/main/reports)

## Run locally

Tested on Linux with Python 3.14. Run the following in a terminal.

```bash
git clone https://github.com/Hanzzalaaa/hearth-voice-backend.git backend
cd backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
cp -n .env.example .env
```

For a live call, edit the local `.env`. Set `OPENAI_API_KEY` to your own key with access to `gpt-live-1.1`. Set `AGENTPLACE_MCP_URL` to `https://4jl6aglueg2l.run.agentplace.io/mcp`. Keep `AGENTPLACE_TOOL='askAgent'` and `AGENTPLACE_INPUT_FIELD='message'`. Leave `AGENTPLACE_TOKEN` empty unless the deployment requires a token. Keep all credentials on the server. Never commit the local configuration file.

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open [health](http://127.0.0.1:8000/health) to check for missing settings. This does not verify access to either provider. In a second terminal follow the [frontend setup](https://github.com/Hanzzalaaa/hearth-voice-frontend#run-locally). Use exactly `http://localhost:3000` in your browser. If you change the frontend address, update `BROWSER_ORIGIN` to match and restart the backend.

The appointment timezone defaults to `Asia/Karachi`. Use fictional data. Live calls can incur provider charges. The UI and recorded examples work without credentials. This is a local prototype with no real dispatch or persistent bookings.

## Reproduce the confirmation fix offline

A caller could say “Yeah, it looks good” and still hear the same recap again. The initial validator rejected common approvals. The revised version checks the whole caller reply and requires matching details, a fresh approval and a confirm decision from Luna before saving.

Run from the backend directory with the virtual environment active and the Unix `patch` utility installed. The earlier validator runs in a temporary copy.

```bash
tmp=$(mktemp -d)
cp -R app scripts "$tmp/"
(cd "$tmp" && patch -p0) < benchmarks/confirmation-baseline.patch
(cd "$tmp" && python -m scripts.confirmation_benchmark)
python -m scripts.confirmation_benchmark
```

The replay supplies a simulated confirm decision to test local validation in isolation. Clear approvals accepted rose from 4/10 to 10/10. Instructions to repeat the full recap fell from 6 to 0. Both versions rejected all 12 unsafe replies. Live booking outcomes and timing estimates are reported separately in the [test report](https://github.com/Hanzzalaaa/hearth-voice-frontend/tree/main/reports).
