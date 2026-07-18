import sys
import time
import httpx

ORCHESTRATOR_URL = "http://localhost:9000"

def print_help():
    print("Usage: python cli.py build \"<prompt>\" [--max-iters <n>]")
    sys.exit(1)

def main():
    if len(sys.argv) < 3 or sys.argv[1] != "build":
        print_help()

    prompt = sys.argv[2]
    max_iters = 15

    # Check for optional max-iters argument
    if "--max-iters" in sys.argv:
        try:
            idx = sys.argv.index("--max-iters")
            max_iters = int(sys.argv[idx + 1])
        except (ValueError, IndexError):
            print("Invalid max-iters value")
            sys.exit(1)

    print(f"[STARTING] Initializing Bifurcation Loop with prompt:")
    print(f"  \"{prompt}\"")
    print(f"  Max Iterations: {max_iters}")
    print("-" * 60)

    client = httpx.Client(timeout=10.0)

    # Start session
    try:
        resp = client.post(
            f"{ORCHESTRATOR_URL}/session/start",
            json={"prompt": prompt, "max_iterations": max_iters}
        )
        if resp.status_code != 200:
            print(f"[ERROR] Failed to start session: {resp.status_code} - {resp.text}")
            sys.exit(1)
        
        session_id = resp.json()["session_id"]
        print(f"[STARTED] Session ID: {session_id}")
    except Exception as e:
        print(f"[ERROR] Failed to connect to Orchestrator at {ORCHESTRATOR_URL}: {e}")
        print("Make sure Orchestrator is running on port 9000.")
        sys.exit(1)

    # Poll session status
    last_iter = 0
    while True:
        try:
            resp = client.get(f"{ORCHESTRATOR_URL}/session/{session_id}")
            if resp.status_code != 200:
                print(f"[ERROR] Failed to fetch session status: {resp.status_code}")
                time.sleep(3)
                continue
            
            data = resp.json()
            status = data["status"]
            curr_iter = data["current_iteration"]

            # Print progress when iteration changes
            if curr_iter > last_iter:
                print(f"[ITERATION {curr_iter}] Architect generating code, building container...")
                last_iter = curr_iter

            # Print latest iteration status if running or crashed
            if data.get("iterations"):
                latest_it = data["iterations"][-1]
                it_status = latest_it["status"]
                
                if it_status == "running":
                    print(f"  [RUNNING] Sandbox container {latest_it['container_id'][:12]} undergoing Chaos Monkey bombardment...")
                elif it_status == "crashed":
                    print(f"  [CRASHED] Tripwire triggered! Container killed.")
                    # Fetch and display short post-mortem summary
                    import json
                    if latest_it.get("post_mortem"):
                        pm = json.loads(latest_it["post_mortem"])
                        print(f"    - Trigger pattern: {pm.get('trigger_pattern')}")
                        print(f"    - Trigger line:    {pm.get('trigger_line')}")
                        print(f"    - Severity:        {pm.get('severity')}")
                    print(f"  [RETRACTING] Feeding post-mortem back to Architect...")
                    # Advance state
                    last_iter = curr_iter # prevent double logging of iteration header

            if status == "success":
                print("-" * 60)
                print(f"[SUCCESS] Code survived all checks!")
                print(f"[SUCCESS] Codebase exported to ./synthetica_output")
                break
            elif status == "failed":
                print("-" * 60)
                print(f"[FAILED] Bifurcation loop ended without success. Max iterations reached.")
                break

        except Exception as e:
            print(f"[WARNING] Connection glitch: {e}")
            
        time.sleep(3)

if __name__ == "__main__":
    main()
