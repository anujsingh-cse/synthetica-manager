"use client";

import React, { useState, useEffect, useRef, useCallback } from 'react';
import ReactFlow, { 
  Background, 
  Controls, 
  MiniMap,
  MarkerType,
  Node,
  Edge
} from 'reactflow';
import { Shield, Brain, Terminal as TerminalIcon, Cpu, Play, HelpCircle, Activity } from 'lucide-react';

export default function WarRoom() {
  const [wsStatus, setWsStatus] = useState<'disconnected' | 'connected'>('disconnected');
  const [loopState, setLoopState] = useState<string>('idle');
  const [iteration, setIteration] = useState<number>(0);
  
  // Custom nodes data
  const [architectCode, setArchitectCode] = useState<string>('// Waiting for NIM start...\n');
  const [sandboxStatus, setSandboxStatus] = useState<string>('Idle');
  const [sandboxDetails, setSandboxDetails] = useState<string>('Container: None');
  const [tripwireTripped, setTripwireTripped] = useState<boolean>(false);
  const [postMortemLog, setPostMortemLog] = useState<string>('');
  const [screenShake, setScreenShake] = useState<boolean>(false);

  // Swarm canvas reference
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [isSwarmActive, setIsSwarmActive] = useState<boolean>(false);

  // Setup WebSocket connection
  useEffect(() => {
    let ws: WebSocket;
    let reconnectTimeout: NodeJS.Timeout;

    function connect() {
      ws = new WebSocket('ws://localhost:8000/ws');
      
      ws.onopen = () => {
        setWsStatus('connected');
      };

      ws.onmessage = (event) => {
        try {
          const payload = JSON.parse(event.data);
          const { event: evType, iteration: iterCount, data } = payload;
          setIteration(iterCount);

          if (evType === 'state_update') {
            setLoopState(data.state);
            if (data.state === 'generating') {
              setSandboxStatus('Awaiting Code');
              setSandboxDetails('Building image context...');
              setTripwireTripped(false);
              setIsSwarmActive(false);
            } else if (data.state === 'building') {
              setSandboxStatus('Building Image');
              setSandboxDetails('Docker compiles dependencies...');
            } else if (data.state === 'running') {
              setSandboxStatus('Running Sandbox');
              setSandboxDetails(`Container: ${data.container_id.slice(0, 12)} | Port: ${data.host_port}`);
            } else if (data.state === 'under_attack') {
              setSandboxStatus('Under Attack');
              setIsSwarmActive(true);
            } else if (data.state === 'victory') {
              setSandboxStatus('Verified Bulletproof');
              setSandboxDetails('FASTAPI SERVER APPROVED');
              setIsSwarmActive(false);
            }
          } 
          
          else if (evType === 'llm_thinking') {
            setArchitectCode(data.full);
          } 
          
          else if (evType === 'swarm_deployed') {
            setIsSwarmActive(true);
          } 
          
          else if (evType === 'crash_detected') {
            setTripwireTripped(true);
            setScreenShake(true);
            setSandboxStatus('Crashed');
            setIsSwarmActive(false);
            
            const logContent = `[Post-Mortem: Iteration ${iterCount}]\n` +
              `Error Type: ${data.error_type}\n` +
              `------------------------\n` +
              data.log_tail.join('\n');
            
            setPostMortemLog(logContent);
            setTimeout(() => setScreenShake(false), 800);
          }
        } catch (e) {
          console.error("Failed to parse event:", e);
        }
      };

      ws.onclose = () => {
        setWsStatus('disconnected');
        reconnectTimeout = setTimeout(connect, 3000);
      };

      ws.onerror = () => {
        ws.close();
      };
    }

    connect();

    return () => {
      if (ws) ws.close();
      clearTimeout(reconnectTimeout);
    };
  }, []);

  // Swarm Particles Animation
  useEffect(() => {
    if (!isSwarmActive) return;

    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    let animFrameId: number;

    // Resizing
    canvas.width = window.innerWidth;
    canvas.height = window.innerHeight;

    class Particle {
      x: number;
      y: number;
      targetX: number;
      targetY: number;
      speed: number;
      vx: number;
      vy: number;
      active: boolean;
      size: number;

      constructor(startX: number, startY: number, targetX: number, targetY: number) {
        this.x = startX + (Math.random() - 0.5) * 10;
        this.y = startY + (Math.random() - 0.5) * 10;
        this.targetX = targetX + (Math.random() - 0.5) * 60;
        this.targetY = targetY + (Math.random() - 0.5) * 60;
        this.speed = 3 + Math.random() * 5;
        
        const dx = this.targetX - this.x;
        const dy = this.targetY - this.y;
        const dist = Math.sqrt(dx * dx + dy * dy);
        
        this.vx = (dx / dist) * this.speed;
        this.vy = (dy / dist) * this.speed;
        this.active = true;
        this.size = 1 + Math.random() * 2;
      }

      update() {
        this.x += this.vx;
        this.y += this.vy;
        const dx = this.targetX - this.x;
        const dy = this.targetY - this.y;
        if (Math.sqrt(dx * dx + dy * dy) < 15) {
          this.active = false;
        }
      }

      draw(context: CanvasRenderingContext2D) {
        context.beginPath();
        context.arc(this.x, this.y, this.size, 0, Math.PI * 2);
        context.fillStyle = 'rgba(255, 7, 58, 0.7)';
        context.fill();
      }
    }

    const particlesList: Particle[] = [];

    const animate = () => {
      ctx.clearRect(0, 0, canvas.width, canvas.height);

      // Find node elements
      const advNode = document.querySelector('[data-id="adversary"]');
      const sandNode = document.querySelector('[data-id="sandbox"]');

      if (advNode && sandNode) {
        const advRect = advNode.getBoundingClientRect();
        const sandRect = sandNode.getBoundingClientRect();

        const startX = advRect.left + advRect.width / 2;
        const startY = advRect.top + advRect.height / 2;
        const targetX = sandRect.left + sandRect.width / 2;
        const targetY = sandRect.top + sandRect.height / 2;

        // Spawn particles
        if (particlesList.length < 300) {
          for (let k = 0; k < 12; k++) {
            particlesList.push(new Particle(startX, startY, targetX, targetY));
          }
        }
      }

      for (let i = particlesList.length - 1; i >= 0; i--) {
        const p = particlesList[i];
        p.update();
        if (p.active) {
          p.draw(ctx);
        } else {
          particlesList.splice(i, 1);
        }
      }

      animFrameId = requestAnimationFrame(animate);
    };

    animate();

    return () => {
      cancelAnimationFrame(animFrameId);
    };
  }, [isSwarmActive]);

  // Handle start trigger button
  const handleStartLoop = async () => {
    try {
      await fetch('http://localhost:8000/start', { method: 'POST' });
    } catch (e) {
      console.error(e);
    }
  };

  // Handle stop trigger button
  const handleStopLoop = async () => {
    try {
      await fetch('http://localhost:8000/stop', { method: 'POST' });
    } catch (e) {
      console.error(e);
    }
  };

  // Node components mapping
  const nodes: Node[] = [
    {
      id: 'architect',
      type: 'default',
      position: { x: 80, y: 150 },
      data: {
        label: (
          <div className="node-content">
            <div className="node-title">
              <Brain size={16} color="#00f2fe" /> The Architect
            </div>
            <div style={{ fontSize: '11px', marginBottom: '8px' }}>
              NVIDIA Llama 3 API generating code context.
            </div>
            <div className="code-stream">{architectCode}</div>
          </div>
        )
      },
      className: `node-architect ${loopState === 'generating' ? 'active' : ''}`
    },
    {
      id: 'sandbox',
      type: 'default',
      position: { x: 500, y: 220 },
      data: {
        label: (
          <div className="node-content">
            <div className="node-title">
              <Cpu size={16} color="#39ff14" /> The Sandbox
            </div>
            <div style={{ fontWeight: 'bold', fontSize: '13px', color: '#39ff14', marginBottom: '6px' }}>
              Status: {sandboxStatus}
            </div>
            <div style={{ fontSize: '11px', fontFamily: 'monospace', color: '#8892b0' }}>
              {sandboxDetails}
            </div>
          </div>
        )
      },
      className: `node-sandbox ${loopState === 'running' ? 'active' : ''} ${loopState === 'under_attack' ? 'attacked' : ''}`
    },
    {
      id: 'adversary',
      type: 'default',
      position: { x: 500, y: 30 },
      data: {
        label: (
          <div className="node-content">
            <div className="node-title">
              <Shield size={16} color="#ff5e00" /> The Adversary
            </div>
            <div style={{ fontSize: '11px', marginBottom: '4px' }}>
              Chaos Monkey Swarm Node
            </div>
            <div style={{ fontWeight: 'bold', fontSize: '12px', color: isSwarmActive ? '#ff073a' : '#8892b0' }}>
              {isSwarmActive ? 'Swarming: 1,000 Goroutines' : 'Ready'}
            </div>
          </div>
        )
      },
      className: `node-adversary ${isSwarmActive ? 'active' : ''}`
    },
    {
      id: 'tripwire',
      type: 'default',
      position: { x: 920, y: 150 },
      data: {
        label: (
          <div className="node-content">
            <div className="node-title">
              <TerminalIcon size={16} color={tripwireTripped ? '#ff073a' : '#fff'} /> The Tripwire
            </div>
            <div style={{ fontSize: '11px', color: tripwireTripped ? '#ff073a' : '#8892b0' }}>
              {tripwireTripped ? 'CRASH SIGNATURE REGISTERED' : 'Subscribed to log streams'}
            </div>
            {tripwireTripped && (
              <div className="terminal-viewer">
                <div className="terminal-title">ALERT DETECTED</div>
                {postMortemLog}
              </div>
            )}
          </div>
        )
      },
      className: `node-tripwire ${tripwireTripped ? 'tripped' : ''}`
    }
  ];

  // Edges connecting nodes
  const edges: Edge[] = [
    {
      id: 'e-architect-sandbox',
      source: 'architect',
      target: 'sandbox',
      label: 'Deploy Code Context',
      animated: loopState === 'building' || loopState === 'running',
      style: { stroke: '#00f2fe', strokeWidth: 2 },
      markerEnd: { type: MarkerType.ArrowClosed, color: '#00f2fe' }
    },
    {
      id: 'e-adversary-sandbox',
      source: 'adversary',
      target: 'sandbox',
      label: 'Fuzzing & Spike Attack',
      animated: isSwarmActive,
      style: { stroke: '#ff5e00', strokeWidth: 2 },
      markerEnd: { type: MarkerType.ArrowClosed, color: '#ff5e00' }
    },
    {
      id: 'e-sandbox-tripwire',
      source: 'sandbox',
      target: 'tripwire',
      label: 'Stdout/Stderr logs',
      animated: loopState === 'running' || loopState === 'under_attack',
      style: { stroke: '#39ff14', strokeWidth: 2 },
      markerEnd: { type: MarkerType.ArrowClosed, color: '#39ff14' }
    },
    {
      id: 'e-tripwire-architect',
      source: 'tripwire',
      target: 'architect',
      label: 'Feedback Post-Mortem',
      animated: tripwireTripped,
      style: { stroke: '#ff073a', strokeWidth: 2, strokeDasharray: '5,5' },
      markerEnd: { type: MarkerType.ArrowClosed, color: '#ff073a' }
    }
  ];

  return (
    <div className={`dashboard-container ${screenShake ? 'screen-shake' : ''}`}>
      {/* Visual background canvas for Chaos Monkey particles */}
      <canvas ref={canvasRef} className="monkey-canvas" />

      {/* Top Header Bar */}
      <div className="top-header">
        <h1>
          <Activity size={24} color="#00f2fe" />
          SYNTHETICA // WAR ROOM
        </h1>
        <div style={{ display: 'flex', gap: '16px', alignItems: 'center' }}>
          <div className="status-badge status-idle">
            Iteration: <span style={{ color: '#fff', fontWeight: 'bold' }}>{iteration}</span>
          </div>
          <div className={`status-badge status-${loopState}`}>
            State: {loopState}
          </div>
          <div className="status-badge status-idle">
            WS: <span style={{ color: wsStatus === 'connected' ? '#39ff14' : '#ff073a' }}>{wsStatus}</span>
          </div>
          <button 
            onClick={handleStartLoop}
            style={{
              background: 'linear-gradient(90deg, #00f2fe, #4facfe)',
              border: 'none',
              borderRadius: '8px',
              padding: '8px 16px',
              color: '#050508',
              fontWeight: 700,
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              gap: '6px',
              boxShadow: '0 0 15px rgba(0, 242, 254, 0.4)'
            }}
          >
            <Play size={14} fill="#050508" /> START LOOP
          </button>
          <button 
            onClick={handleStopLoop}
            style={{
              background: 'linear-gradient(90deg, #ff073a, #ff5e00)',
              border: 'none',
              borderRadius: '8px',
              padding: '8px 16px',
              color: '#f0f3f8',
              fontWeight: 700,
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              gap: '6px',
              boxShadow: '0 0 15px rgba(255, 7, 58, 0.4)'
            }}
          >
            <Shield size={14} color="#f0f3f8" /> STOP LOOP
          </button>
        </div>
      </div>

      {/* React Flow Viewer */}
      <div style={{ width: '100%', height: '100%' }}>
        <ReactFlow
          nodes={nodes}
          edges={edges}
          fitView
          nodesDraggable={true}
          style={{ background: 'transparent' }}
        >
          <Background color="rgba(255,255,255,0.03)" gap={20} size={1} />
          <Controls showInteractive={false} />
        </ReactFlow>
      </div>
    </div>
  );
}
