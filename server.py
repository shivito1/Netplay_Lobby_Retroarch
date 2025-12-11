from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Dict, List, Optional
import uuid
import asyncio
from datetime import datetime

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Active lobbies storage
lobbies: Dict[str, dict] = {}
# Active WebSocket connections
connections: Dict[str, WebSocket] = {}

class CreateLobby(BaseModel):
    player_name: str
    game_name: str
    rom_hash: str
    core: str
    host_ip: str
    port: int = 55556
    network_mode: str = "LAN"  # LAN or WAN
    cover_art_url: Optional[str] = None

class JoinLobby(BaseModel):
    player_name: str
    lobby_id: str
    rom_hash: str

@app.get("/")
async def root():
    return {"message": "RetroArch Netplay Lobby Server", "active_lobbies": len(lobbies)}

@app.post("/lobby/create")
async def create_lobby(lobby: CreateLobby):
    lobby_id = str(uuid.uuid4())
    lobbies[lobby_id] = {
        "id": lobby_id,
        "host_name": lobby.player_name,
        "game_name": lobby.game_name,
        "rom_hash": lobby.rom_hash,
        "core": lobby.core,
        "host_ip": lobby.host_ip,
        "port": lobby.port,
        "network_mode": lobby.network_mode,
        "cover_art_url": lobby.cover_art_url,
        "status": "waiting",
        "created_at": datetime.now().isoformat(),
        "client_name": None
    }
    
    # Notify all connected clients about new lobby
    await broadcast_lobby_list()
    
    return {"lobby_id": lobby_id, "status": "created"}

@app.get("/lobby/list")
async def list_lobbies():
    # Return only waiting lobbies
    active_lobbies = {
        lid: lobby for lid, lobby in lobbies.items() 
        if lobby["status"] == "waiting"
    }
    return {"lobbies": list(active_lobbies.values())}

@app.post("/lobby/join")
async def join_lobby(join: JoinLobby):
    if join.lobby_id not in lobbies:
        return {"error": "Lobby not found"}, 404
    
    lobby = lobbies[join.lobby_id]
    
    if lobby["status"] != "waiting":
        return {"error": "Lobby is not available"}, 400
    
    # Verify ROM hash matches
    if lobby["rom_hash"] != join.rom_hash:
        return {"error": "ROM hash mismatch. You need the exact same ROM file."}, 400
    
    # Update lobby status
    lobby["status"] = "matched"
    lobby["client_name"] = join.player_name
    
    # Prepare connection details
    connection_info = {
        "host_ip": lobby["host_ip"],
        "port": lobby["port"],
        "core": lobby["core"],
        "game_name": lobby["game_name"]
    }
    
    # Notify host via WebSocket to start their game
    host_notified = False
    for client_id, ws in connections.items():
        try:
            # Send to all connections and let them filter by lobby_id
            await ws.send_json({
                "type": "start_game_host",
                "lobby_id": join.lobby_id,
                "client_name": join.player_name,
                "connection_info": connection_info
            })
            host_notified = True
        except:
            pass
    
    if not host_notified:
        return {"error": "Host is not connected"}, 400
    
    return {
        "status": "matched",
        "connection_info": connection_info,
        "host_name": lobby["host_name"]
    }

@app.delete("/lobby/{lobby_id}")
async def delete_lobby(lobby_id: str):
    if lobby_id in lobbies:
        del lobbies[lobby_id]
        await broadcast_lobby_list()
        return {"status": "deleted"}
    return {"error": "Lobby not found"}, 404

@app.websocket("/ws/{client_id}")
async def websocket_endpoint(websocket: WebSocket, client_id: str):
    await websocket.accept()
    connections[client_id] = websocket
    
    try:
        # Send initial lobby list
        await websocket.send_json({
            "type": "lobby_list",
            "lobbies": list(lobbies.values())
        })
        
        while True:
            # Keep connection alive and receive any client messages
            data = await websocket.receive_json()
            
            if data.get("type") == "ping":
                await websocket.send_json({"type": "pong"})
            
    except WebSocketDisconnect:
        if client_id in connections:
            del connections[client_id]
        
        # Clean up any lobbies associated with this client
        lobbies_to_remove = [
            lid for lid, lobby in lobbies.items()
            if lid == client_id
        ]
        for lid in lobbies_to_remove:
            del lobbies[lid]
        
        await broadcast_lobby_list()

async def broadcast_lobby_list():
    """Broadcast updated lobby list to all connected clients"""
    active_lobbies = {
        lid: lobby for lid, lobby in lobbies.items() 
        if lobby["status"] == "waiting"
    }
    
    message = {
        "type": "lobby_list",
        "lobbies": list(active_lobbies.values())
    }
    
    disconnected = []
    for client_id, ws in connections.items():
        try:
            await ws.send_json(message)
        except:
            disconnected.append(client_id)
    
    # Clean up disconnected clients
    for client_id in disconnected:
        del connections[client_id]

# Cleanup old lobbies periodically
@app.on_event("startup")
async def startup_event():
    asyncio.create_task(cleanup_old_lobbies())

async def cleanup_old_lobbies():
    """Remove lobbies older than 30 minutes"""
    while True:
        await asyncio.sleep(300)  # Check every 5 minutes
        
        now = datetime.now()
        to_remove = []
        
        for lobby_id, lobby in lobbies.items():
            created_at = datetime.fromisoformat(lobby["created_at"])
            age = (now - created_at).total_seconds()
            
            if age > 1800:  # 30 minutes
                to_remove.append(lobby_id)
        
        for lobby_id in to_remove:
            del lobbies[lobby_id]
        
        if to_remove:
            await broadcast_lobby_list()

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)