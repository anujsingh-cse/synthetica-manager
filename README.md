# Synthetica: The Infinite Self-Healing Sandbox

Synthetica is an autonomous systems engineering environment that turns an LLM from a code generator into a self-healing agent capable of surviving a real-time chaos monkey gauntlet.

It operates as an eternal recursion loop (**Bifurcation Loop**), deploying code inside isolated sandbox bubbles, bombarding them with concurrent attacks, parsing the console streams for crashes, and feeding post-mortems back to the model until the code achieves 100% survival.

---

## 🏗️ System Architecture

The project consists of 4 main components working in coordination:

```mermaid
graph TD
    A[The Architect - Python / NIM Llama 3] -->|Generates Code| B[The Sandbox - Go / Docker Manager]
    C[The Adversary - Go / Chaos Monkey] -->|1,000 requests/sec attack| B
    B -->|Logs stdout/stderr| D[The Tripwire - Rust Parser]
    D -->|Webhooks Post-Mortem on Crash| A
    B -->|Functional Validation health check| A
```

### 1. The Architect (`orchestrator/`)
*   **Tech:** FastAPI, OpenAI SDK, NVIDIA NIM API (`meta/llama-3.1-8b-instruct`).
*   **Role:** Receives prompt goals, calls NIM Llama 3 to generate APIs (Dockerfile + code), packages files into tarball contexts, triggers Go builds, and controls loop recursion.
*   **Self-Healing:** If Rust reports a crash or the sandbox fails validation, it drops temperature to `0.2` (strict logic) and passes the failure traceback back into the context for healing.

### 2. The Sandbox (`container-manager/`)
*   **Tech:** Go (Golang), Docker Engine API.
*   **Role:** Exposes endpoints to build isolated images, spins up containers mapped to dynamic host ports with resource constraints (512MB RAM, 1 CPU limits), streams logs, and force-kills failed containers.

### 3. The Adversary (`container-manager/`)
*   **Tech:** Concurrent Go Goroutines.
*   **Role:** Integrated into the Go Manager `/attack` endpoint. Launches a swarm of **1,000 concurrent requests** hitting the sandbox endpoint with malicious headers, SQL injections, type confusion, and fuzzed payloads.

### 4. The Tripwire (`log-parser/`)
*   **Tech:** Rust.
*   **Role:** Subscribes to the raw log stream from Docker. Natively demultiplexes Docker's 8-byte multiplex headers in real-time, scans lines for panics, tracebacks, segmentation faults, and out-of-memory exits, webhooks reports back to the Orchestrator, and shuts down the crashed container.

### 5. Web War Room Dashboard (`dashboard/`)
*   **Tech:** Next.js, React Flow, Lucide Icons, HTML5 Canvas.
*   **Role:** Connects via WebSockets to the Python server to visualize the simulation in real time:
    *   **Architect Node**: Streams code tokens live from NVIDIA NIM.
    *   **Sandbox Node**: Glows green when online, pulses orange on build, and shakes on attack.
    *   **Adversary Node**: Spawns a high-fidelity swarm of **1,000 red canvas particles** shooting down to the Sandbox.
    *   **Tripwire Node**: Turns bright red, triggers a full screen shake, and exposes stack traces on sandbox failure.
    *   **Action Panel**: Control controls to start and stop the recursion loop.

---

## 🚀 Getting Started

Follow these steps to run the self-healing simulation and dashboard locally:

### Prerequisites
*   Docker Desktop running on context `default` (`npipe:////./pipe/docker_engine`).
*   NVIDIA NIM API Key set up.

### Step 1: Start Go Container Manager
```powershell
cd container-manager
.\synthetica.exe
```

### Step 2: Start Python Orchestrator
```powershell
# Set API credentials
$env:NVIDIA_API_KEY = "your-nvidia-api-key"

# Install dependencies and start FastAPI
cd orchestrator
pip install -r requirements.txt
python -m uvicorn app.main:app --port 8000
```

### Step 3: Start Web Dashboard
```powershell
cd dashboard
npm install
npm run dev
```

### Step 4: Access War Room
1. Open `http://localhost:3000` in your web browser.
2. Click the glowing **START LOOP** button in the header bar.
3. Watch the system write, test, attack, and heal code live!
