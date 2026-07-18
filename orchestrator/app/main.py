import os
import io
import json
import tarfile
import subprocess
import threading
import time
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from openai import OpenAI  # Use the standard OpenAI SDK
import asyncio

app = FastAPI()

# Initialize the NVIDIA NIM Client (OpenAI compatible)
# Endpoint is NVIDIA's build URL, Key is your NVIDIA API key
client = OpenAI(
    base_url="https://integrate.api.nvidia.com/v1",
    api_key=os.environ.get("NVIDIA_API_KEY")
)

# Pick your weapon: Llama 3.1 8B is blazingly fast and ideal for rapid iterations
NVIDIA_MODEL = "meta/llama-3.1-8b-instruct"

# Global state to track the loop
class LoopState:
    def __init__(self):
        self.is_running = False
        self.iteration = 0
        self.max_iterations = 15
        self.history = []
        self.goal = ""

loop_state = LoopState()

# WebSocket Connection Manager
class ConnectionManager:
    def __init__(self):
        self.active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, message: dict):
        connections = list(self.active_connections)
        for connection in connections:
            try:
                await connection.send_json(message)
            except Exception:
                self.disconnect(connection)

manager = ConnectionManager()
main_loop = None

@app.on_event("startup")
def startup():
    global main_loop
    main_loop = asyncio.get_running_loop()

def send_event_threadsafe(event_type: str, data: dict = None):
    payload = {
        "event": event_type,
        "iteration": loop_state.iteration,
        "data": data or {}
    }
    print(f"[WebSocket Broadcast] event={event_type}")
    if main_loop and main_loop.is_running():
        asyncio.run_coroutine_threadsafe(manager.broadcast(payload), main_loop)

def run_loop_iteration(feedback: dict):
    if main_loop and main_loop.is_running():
        main_loop.run_in_executor(None, trigger_loop, feedback)

# --- 1. THE ARCHITECT PROMPT ---
def build_prompt(goal: str, post_mortem: dict = None) -> str:
    prompt = f"""
    You are the Architect in the Synthetica Sandbox.
    Your goal is to write an API that fulfills this requirement: "{goal}"
    
    CRITICAL: The API server must run on host 0.0.0.0 and port 8000 inside the container.
    Your Dockerfile must EXPOSE port 8000 and run the application on port 8000.

    You must output a single, valid JSON object with EXACTLY this structure:
    {{
        "dockerfile": "string", # The complete Dockerfile to run your code
        "files": [
            {{"path": "main.py", "content": "string"}} # List of all source files
        ]
    }}
    Do not output ANY text outside the JSON object. No markdown blocks, no explanations.
    """

    if post_mortem:
        prompt += f"""
        YOUR PREVIOUS CODE FAILED TERRIBLY.
        Iteration: {post_mortem['iteration']}
        Error Type: {post_mortem['error_type']}
        Stack Trace / Log Tail:
        ---
        {'\n'.join(post_mortem['log_tail'])}
        ---

        You must analyze why it failed, fix the code, and output the COMPLETE updated JSON.
        Do not apologize. Do not explain. Just output the fixed JSON.
        """
    return prompt

# --- 2. LLM CALL & TARBALL GENERATION ---
def generate_code_and_tar(goal: str, post_mortem: dict, image_tag: str) -> bool:
    loop_state.iteration += 1
    print(f"\n[Orchestrator] === ITERATION {loop_state.iteration} ===")
    send_event_threadsafe("state_update", {"state": "generating"})

    prompt = build_prompt(goal, post_mortem)

    print(f"[Orchestrator] Calling Architect ({NVIDIA_MODEL}) via NVIDIA NIM...")

    # Dynamic temperature: lower for logical bug-fixing post-mortems, higher for initial generation
    temperature = 0.7 if post_mortem is None else 0.2

    # OpenAI-compatible API call to NVIDIA with streaming enabled
    response = client.chat.completions.create(
        model=NVIDIA_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=temperature,
        max_tokens=4000,
        stream=True
    )

    raw_text = ""
    for chunk in response:
        if chunk.choices:
            content = chunk.choices[0].delta.content or ""
            if content:
                raw_text += content
                send_event_threadsafe("llm_thinking", {"chunk": content, "full": raw_text})

    try:
        start_idx = raw_text.find('{')
        end_idx = raw_text.rfind('}')
        if start_idx != -1 and end_idx != -1:
            clean_json = raw_text[start_idx:end_idx+1]
            code_data = json.loads(clean_json)
        else:
            raise json.JSONDecodeError("No JSON block found", raw_text, 0)
    except json.JSONDecodeError as je:
        print(f"[Orchestrator] FATAL: Architect failed to output valid JSON. Error: {je}")
        send_event_threadsafe("crash_detected", {
            "error_type": "JSON Parse Error",
            "log_tail": [f"Output was not valid JSON: {raw_text[:500]}"]
        })
        # Feed the JSON error back to the model on the next loop
        fake_post_mortem = {
            "iteration": loop_state.iteration,
            "error_type": "JSON Parse Error",
            "log_tail": [f"Output was not valid JSON: {raw_text[:500]}"]
        }
        loop_state.history.append(fake_post_mortem)
        run_loop_iteration(loop_state.history[-1])
        return False

    # Create an in-memory tarball to send to the Go Manager
    print("[Orchestrator] Packaging code into tarball...")
    tar_buffer = io.BytesIO()
    with tarfile.open(fileobj=tar_buffer, mode="w") as tar:
        # Add Dockerfile
        df_content = code_data["dockerfile"].encode("utf-8")
        df_info = tarfile.TarInfo(name="Dockerfile")
        df_info.size = len(df_content)
        tar.addfile(df_info, io.BytesIO(df_content))

        # Add source files
        for f in code_data["files"]:
            content = f["content"].encode("utf-8")
            info = tarfile.TarInfo(name=f["path"])
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))

    tar_buffer.seek(0)

    # Send to Go Manager to build
    print(f"[Orchestrator] Sending tarball to Go Manager for image: {image_tag}...")
    send_event_threadsafe("state_update", {"state": "building"})
    import requests
    build_url = f"http://localhost:8080/build?tag={image_tag}"
    resp = requests.post(build_url, data=tar_buffer.read())

    if resp.status_code == 200:
        # Run the container
        print("[Orchestrator] Build successful. Deploying to Sandbox...")
        run_url = "http://localhost:8080/run"
        run_resp = requests.post(run_url, json={"image_tag": image_tag})
        if run_resp.status_code == 200:
            run_data = run_resp.json()
            container_id = run_data["container_id"]
            host_port = run_data.get("host_port")
            print(f"[Orchestrator] Container running: {container_id} on port {host_port}")
            send_event_threadsafe("state_update", {
                "state": "running",
                "container_id": container_id,
                "host_port": host_port
            })

            # Spawn the Rust Tripwire to monitor this specific container
            print("[Orchestrator] Deploying Rust Tripwire...")
            env = os.environ.copy()
            env["GO_MANAGER_URL"] = "http://localhost:8080"
            env["ORCHESTRATOR_URL"] = "http://localhost:8000"
            # Use native Windows path for target release executable
            subprocess.Popen(
                ["C:\\tmp\\synthetica-rust-target\\release\\synthetica-tripwire.exe", container_id],
                env=env
            )

            # UNLEASH THE CHAOS MONKEY
            print("[Orchestrator] Unleashing Chaos Monkey Swarm...")
            send_event_threadsafe("state_update", {"state": "under_attack"})
            attack_url = f"http://localhost:8080/attack?id={container_id}"
            send_event_threadsafe("swarm_deployed", {"target": attack_url})
            try:
                requests.post(attack_url, timeout=2)
            except requests.exceptions.ReadTimeout:
                pass # Expected, the attack endpoint spawns goroutines and returns immediately

            # Wait for attack to finish and check if survived and functional
            print("[Orchestrator] Waiting 6 seconds for attack swarm to finish and verifying container...")
            time.sleep(6)

            # Check if container is still running and check /health
            verify_url = f"http://localhost:{host_port}/health"
            error_detail = None
            try:
                verify_resp = requests.get(verify_url, timeout=3)
                if verify_resp.status_code == 200:
                    try:
                        res_json = verify_resp.json()
                        if res_json.get("status") == "ok":
                            print(f"\n[Orchestrator] ===============================================")
                            print(f"[Orchestrator] SUCCESS! SYNTHETICA GOAL ACHIEVED IN ITERATION {loop_state.iteration}!")
                            print(f"[Orchestrator] Bulletproof, production-grade server is live!")
                            print(f"[Orchestrator] ===============================================\n")
                            send_event_threadsafe("state_update", {"state": "victory"})
                            loop_state.is_running = False
                            return True
                        else:
                            error_detail = f"Response JSON was: {res_json} (expected status: 'ok')"
                    except Exception:
                        error_detail = f"Response body was not valid JSON: {verify_resp.text}"
                else:
                    error_detail = f"Endpoint /health returned HTTP {verify_resp.status_code}"
            except Exception as e:
                error_detail = f"Failed to connect to /health endpoint: {e}"

            if not loop_state.is_running:
                return False

            # If verification failed, prepare post-mortem
            print(f"[Orchestrator] Verification failed: {error_detail}")

            # Kill container
            kill_url = f"http://localhost:8080/kill?id={container_id}"
            try:
                requests.get(kill_url)
            except Exception:
                pass

            fake_post_mortem = {
                "iteration": loop_state.iteration,
                "error_type": "Functional Validation Failure",
                "log_tail": [
                    "The container survived the attack, but failed functional verification.",
                    "Goal required a '/health' endpoint returning {'status': 'ok'}.",
                    f"Error encountered: {error_detail}"
                ]
            }
            send_event_threadsafe("crash_detected", {
                "error_type": "Functional Validation Failure",
                "log_tail": fake_post_mortem["log_tail"]
            })

            # Avoid duplicate loop execution if tripwire woke up
            current_iter = loop_state.iteration
            time.sleep(1)
            if loop_state.iteration == current_iter and loop_state.is_running:
                run_loop_iteration(fake_post_mortem)

            return False
    else:
        print("[Orchestrator] Docker Build Failed. Sending build error as post-mortem.")
        send_event_threadsafe("crash_detected", {
            "error_type": "Docker Build Failure",
            "log_tail": [resp.text]
        })
        # If the build fails, we simulate a post-mortem to feed it back to the loop
        fake_post_mortem = {
            "iteration": loop_state.iteration,
            "error_type": "Docker Build Failure",
            "log_tail": [resp.text]
        }
        loop_state.history.append(fake_post_mortem)
        run_loop_iteration(loop_state.history[-1])
        return False

# --- 3. THE FASTAPI ENDPOINTS ---
@app.post("/start")
def start_synthetica(request: Request):
    """Kicks off the infinite loop."""
    if loop_state.is_running:
        return {"status": "already_running"}

    loop_state.is_running = True
    goal = "Create a FastAPI app with one endpoint: /health that returns {'status': 'ok'}. It must be able to handle 1000 concurrent requests without crashing."
    loop_state.goal = goal

    run_loop_iteration({"initial_goal": goal})
    return {"status": "Synthetica Loop Initiated"}

@app.post("/stop")
def stop_synthetica(request: Request):
    """Halts the infinite loop."""
    loop_state.is_running = False
    send_event_threadsafe("state_update", {"state": "idle"})
    print("[Orchestrator] Loop halted by user request.")
    return {"status": "Synthetica Loop Halted"}

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        # Emit current loop state on initial connection
        await websocket.send_json({
            "event": "state_update",
            "iteration": loop_state.iteration,
            "data": {
                "state": "idle" if not loop_state.is_running else "running"
            }
        })
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)

@app.post("/orchestrator/post-mortem")
async def receive_postmortem(request: Request):
    """Webhook called by the Rust Tripwire when a crash is detected."""
    post_mortem = await request.json()
    print(f"\n[Orchestrator] POST-MORTEM RECEIVED: {post_mortem['error_type']}")

    send_event_threadsafe("crash_detected", {
        "error_type": post_mortem['error_type'],
        "log_tail": post_mortem['log_tail']
    })

    if loop_state.iteration >= loop_state.max_iterations:
        print("[Orchestrator] MAX ITERATIONS REACHED. SYNTHETICA SHUTTING DOWN.")
        loop_state.is_running = False
        return {"status": "max_iterations_reached"}

    post_mortem['iteration'] = loop_state.iteration
    loop_state.history.append(post_mortem)

    run_loop_iteration(post_mortem)
    return {"status": "loop_continuing"}

def trigger_loop(feedback: dict):
    """The infinite recursion driver."""
    if "initial_goal" in feedback:
        image_tag = f"synthetica-code:latest"
        generate_code_and_tar(feedback["initial_goal"], None, image_tag)
    else:
        image_tag = f"synthetica-code:latest"
        time.sleep(2)
        generate_code_and_tar(loop_state.goal, feedback, image_tag)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
