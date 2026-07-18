package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net/http"
	"strings"
	"sync"
	"time"

	"github.com/docker/docker/api/types"
	"github.com/docker/docker/api/types/container"
	"github.com/docker/docker/api/types/network"
	"github.com/docker/docker/client"
	"github.com/docker/go-connections/nat"
)

// Server holds the Docker client.
type Server struct {
	cli *client.Client
}

// ---------- Models ----------

type RunRequest struct {
	ImageTag string `json:"image_tag"`
}

type RunResponse struct {
	ContainerID string `json:"container_id"`
	HostPort    string `json:"host_port"`
}

// ---------- /build ----------
// POST /build?tag=synthetica/sandbox:v1
// Body: raw tar stream (Docker build context with Dockerfile inside)

func (s *Server) handleBuild(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "Method not allowed", http.StatusMethodNotAllowed)
		return
	}

	imageTag := r.URL.Query().Get("tag")
	if imageTag == "" {
		http.Error(w, "Missing 'tag' query parameter", http.StatusBadRequest)
		return
	}

	ctx := context.Background()
	buildResp, err := s.cli.ImageBuild(ctx, r.Body, types.ImageBuildOptions{
		Tags:       []string{imageTag},
		Dockerfile: "Dockerfile", // Architect must always generate a Dockerfile
		Remove:     true,
	})
	if err != nil {
		http.Error(w, fmt.Sprintf("Build failed: %v", err), http.StatusInternalServerError)
		return
	}
	defer buildResp.Body.Close()

	dec := json.NewDecoder(buildResp.Body)
	var buildErr error
	for {
		var msg map[string]interface{}
		if err := dec.Decode(&msg); err != nil {
			if err == io.EOF {
				break
			}
			buildErr = fmt.Errorf("failed to parse build log: %v", err)
			break
		}

		if stream, ok := msg["stream"].(string); ok {
			fmt.Print(stream)
		}

		if errStr, ok := msg["error"].(string); ok {
			buildErr = fmt.Errorf("docker build error: %s", errStr)
			fmt.Printf("ERROR: %s\n", errStr)
		}
	}

	if buildErr != nil {
		http.Error(w, buildErr.Error(), http.StatusInternalServerError)
		return
	}

	w.WriteHeader(http.StatusOK)
	json.NewEncoder(w).Encode(map[string]string{"status": "built", "image": imageTag})
}

// ---------- /run ----------
// POST /run
// Body: {"image_tag": "synthetica/sandbox:v1"}

func (s *Server) handleRun(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "Method not allowed", http.StatusMethodNotAllowed)
		return
	}

	var req RunRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		http.Error(w, "Invalid JSON", http.StatusBadRequest)
		return
	}

	ctx := context.Background()

	// 1. Create isolated network (ignore error if already exists)
	s.cli.NetworkCreate(ctx, "synthetica-isolated", network.CreateOptions{
		Driver:   "bridge",
		Internal: false,
	})

	// 2. Create container with port mapping and resource limits
	resp, err := s.cli.ContainerCreate(ctx, &container.Config{
		Image: req.ImageTag,
		ExposedPorts: nat.PortSet{
			"8000/tcp": struct{}{},
		},
	}, &container.HostConfig{
		NetworkMode: "synthetica-isolated",
		PortBindings: nat.PortMap{
			"8000/tcp": []nat.PortBinding{
				{
					HostIP:   "127.0.0.1",
					HostPort: "", // random host port
				},
			},
		},
		Resources: container.Resources{
			Memory:   512 * 1024 * 1024, // 512MB hard cap
			NanoCPUs: 1e9,               // 1 CPU limit
		},
	}, nil, nil, "")
	if err != nil {
		http.Error(w, fmt.Sprintf("Container create failed: %v", err), http.StatusInternalServerError)
		return
	}

	// 3. Start container
	if err := s.cli.ContainerStart(ctx, resp.ID, container.StartOptions{}); err != nil {
		http.Error(w, fmt.Sprintf("Container start failed: %v", err), http.StatusInternalServerError)
		return
	}

	// Get host port
	inspect, err := s.cli.ContainerInspect(ctx, resp.ID)
	var hostPort string
	if err == nil {
		if bindings, ok := inspect.NetworkSettings.Ports["8000/tcp"]; ok && len(bindings) > 0 {
			hostPort = bindings[0].HostPort
		}
	}

	w.WriteHeader(http.StatusOK)
	json.NewEncoder(w).Encode(RunResponse{
		ContainerID: resp.ID,
		HostPort:    hostPort,
	})
}

// ---------- /logs ----------
// GET /logs?id=<container_id>
// Streams raw Docker log output. Rust Log Parser will consume this.

func (s *Server) handleLogs(w http.ResponseWriter, r *http.Request) {
	containerID := r.URL.Query().Get("id")
	if containerID == "" {
		http.Error(w, "Missing 'id' parameter", http.StatusBadRequest)
		return
	}

	ctx := context.Background()
	out, err := s.cli.ContainerLogs(ctx, containerID, container.LogsOptions{
		ShowStdout: true,
		ShowStderr: true,
		Follow:     true, // Real-time stream
		Timestamps: true,
	})
	if err != nil {
		http.Error(w, fmt.Sprintf("Failed to get logs: %v", err), http.StatusInternalServerError)
		return
	}
	defer out.Close()

	// Stream raw logs back to client.
	// Docker multiplexed stream has 8-byte header per frame.
	// Rust Log Parser handles stripping natively for max performance.
	w.Header().Set("Content-Type", "text/plain")
	w.WriteHeader(http.StatusOK)
	flusher, _ := w.(http.Flusher)

	io.Copy(w, out)
	if flusher != nil {
		flusher.Flush()
	}
}

// ---------- /kill ----------
// GET /kill?id=<container_id>
// Kills with SIGKILL and force-removes immediately.

func (s *Server) handleKill(w http.ResponseWriter, r *http.Request) {
	containerID := r.URL.Query().Get("id")
	if containerID == "" {
		http.Error(w, "Missing 'id' parameter", http.StatusBadRequest)
		return
	}

	ctx := context.Background()

	// Kill with extreme prejudice
	err := s.cli.ContainerKill(ctx, containerID, "SIGKILL")
	if err != nil {
		http.Error(w, fmt.Sprintf("Failed to kill container: %v", err), http.StatusInternalServerError)
		return
	}

	// Cleanup immediately
	s.cli.ContainerRemove(ctx, containerID, container.RemoveOptions{
		Force: true,
	})

	w.WriteHeader(http.StatusOK)
	json.NewEncoder(w).Encode(map[string]string{"status": "killed", "id": containerID})
}

// ---------- main ----------

func main() {
	cli, err := client.NewClientWithOpts(client.FromEnv, client.WithAPIVersionNegotiation())
	if err != nil {
		log.Fatalf("Failed to connect to Docker daemon: %v", err)
	}

	s := &Server{cli: cli}

	mux := http.NewServeMux()
	mux.HandleFunc("/build", s.handleBuild)
	mux.HandleFunc("/run", s.handleRun)
	mux.HandleFunc("/logs", s.handleLogs)
	mux.HandleFunc("/kill", s.handleKill)
	mux.HandleFunc("/attack", s.handleAttack)

	log.Println("Synthetica Manager listening on :8080")
	log.Fatal(http.ListenAndServe(":8080", mux))
}

// ---------- /attack ----------
// POST /attack?id=<container_id>

func (s *Server) handleAttack(w http.ResponseWriter, r *http.Request) {
	containerID := r.URL.Query().Get("id")
	if containerID == "" {
		http.Error(w, "Missing 'id' parameter", http.StatusBadRequest)
		return
	}

	ctx := context.Background()

	// 1. Inspect container
	containerJSON, err := s.cli.ContainerInspect(ctx, containerID)
	if err != nil {
		http.Error(w, "Failed to inspect container", http.StatusInternalServerError)
		return
	}

	// 2. Discover endpoint. Check host port mapping first (for native Windows host support)
	var targetURL string
	bindings, ok := containerJSON.NetworkSettings.Ports["8000/tcp"]
	if ok && len(bindings) > 0 {
		targetURL = fmt.Sprintf("http://127.0.0.1:%s", bindings[0].HostPort)
	} else {
		// Fallback: extract the internal bridge IP on isolated network
		var targetIP string
		for _, net := range containerJSON.NetworkSettings.Networks {
			targetIP = net.IPAddress
			break
		}
		if targetIP == "" {
			http.Error(w, "Container has no exposed port or IP on isolated network", http.StatusInternalServerError)
			return
		}
		targetURL = fmt.Sprintf("http://%s:8000", targetIP)
	}

	// 3. Deploy the Swarm
	log.Printf("[Chaos Monkey] Deploying 1000 concurrent goroutine attackers against: %s", targetURL)
	go swarm(targetURL)

	w.WriteHeader(http.StatusOK)
	json.NewEncoder(w).Encode(map[string]string{
		"status": "swarm_deployed",
		"target": targetURL,
	})
}

func swarm(targetURL string) {
	var wg sync.WaitGroup
	numAttackers := 1000

	payloads := []string{
		`{"data": "%s%s%s%s%s"}`, // Fuzzing
		`{"name": null, "value": [1, "a", {}]}`, // Type confusion
		`{"sql_injection": "' OR 1=1; DROP TABLE users--"}`,
		`{"oversized": "` + strings.Repeat("A", 100000) + `"}`, // Memory exhaustion
	}

	for i := 0; i < numAttackers; i++ {
		wg.Add(1)
		go func(attackerID int) {
			defer wg.Done()

			client := &http.Client{
				Timeout: 2 * time.Second,
			}

			// Rapid fire loop (fires for a bounded duration or until container dies)
			for r := 0; r < 100; r++ {
				payload := payloads[attackerID%len(payloads)]
				
				// Send to both "/" and "/health" or similar fallback paths
				url := targetURL
				if r%2 == 0 {
					url = targetURL + "/health"
				}

				resp, err := client.Post(url, "application/json", bytes.NewBufferString(payload))
				if err != nil {
					// Connection refused/crashed, exit early
					return
				}
				resp.Body.Close()

				time.Sleep(10 * time.Millisecond)
			}
		}(i)
	}

	wg.Wait()
	log.Println("[Chaos Monkey] Swarm finished.")
}
