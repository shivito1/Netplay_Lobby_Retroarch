import customtkinter as ctk
import tkinter as tk
from tkinter import filedialog, messagebox
import requests
import subprocess
import platform
import hashlib
import os
import json
import socket
import threading
import websocket
from pathlib import Path
from PIL import Image

# --- THEME SETTINGS ---
ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")


class RetroArchLobbyApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        # Window Setup
        self.title("RetroArch Netplay Hub")
        self.geometry("1000x700")

        # Data & Config
        self.config_file = "lobby_config.json"
        self.config = self.load_config()
        self.roms = []
        self.lobbies = []
        self.ws = None
        self.ws_thread = None
        self.my_lobby_id = None
        self.current_hosted_rom = None
        self.libretro_games_list = []  # Local cache of available game names
        self.cover_cache = {}  # Cache for loaded cover images
        self.assets_dir = "assets/covers"  # Directory for cover art

        # Layout Grid Configuration
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # --- SIDEBAR (Navigation) ---
        self.sidebar_frame = ctk.CTkFrame(self, width=200, corner_radius=0)
        self.sidebar_frame.grid(row=0, column=0, sticky="nsew")
        self.sidebar_frame.grid_rowconfigure(4, weight=1)

        self.logo_label = ctk.CTkLabel(
            self.sidebar_frame,
            text="NETPLAY\nHUB",
            font=ctk.CTkFont(size=20, weight="bold"),
        )
        self.logo_label.grid(row=0, column=0, padx=20, pady=(20, 10))

        # Navigation Buttons
        self.sidebar_btn_host = ctk.CTkButton(
            self.sidebar_frame, text="Host Game", command=self.show_host_frame
        )
        self.sidebar_btn_host.grid(row=1, column=0, padx=20, pady=10)

        self.sidebar_btn_join = ctk.CTkButton(
            self.sidebar_frame, text="Browser / Join", command=self.show_join_frame
        )
        self.sidebar_btn_join.grid(row=2, column=0, padx=20, pady=10)

        self.sidebar_btn_settings = ctk.CTkButton(
            self.sidebar_frame, text="Settings", command=self.show_settings_frame
        )
        self.sidebar_btn_settings.grid(row=3, column=0, padx=20, pady=10)

        # Status Footer in Sidebar
        self.status_label = ctk.CTkLabel(
            self.sidebar_frame, text="Offline", text_color="gray"
        )
        self.status_label.grid(row=5, column=0, padx=20, pady=10)

        self.connect_btn = ctk.CTkButton(
            self.sidebar_frame,
            text="Connect to Server",
            fg_color="green",
            command=self.connect_to_server,
        )
        self.connect_btn.grid(row=6, column=0, padx=20, pady=20)

        # --- MAIN FRAMES ---
        self.host_frame = HostFrame(self)
        self.join_frame = JoinFrame(self)
        self.settings_frame = SettingsFrame(self)

        # Initial View
        self.show_settings_frame()

        # Load Data
        self.load_libretro_games_list()
        self.load_roms()

    def show_host_frame(self):
        self.select_frame(self.host_frame)

    def show_join_frame(self):
        self.select_frame(self.join_frame)

    def show_settings_frame(self):
        self.select_frame(self.settings_frame)

    def select_frame(self, frame_to_show):
        self.host_frame.grid_forget()
        self.join_frame.grid_forget()
        self.settings_frame.grid_forget()
        frame_to_show.grid(row=0, column=1, sticky="nsew", padx=20, pady=20)

    # --- LOGIC METHODS (Config, ROMS, Network) ---
    def load_config(self):
        default_config = {
            "server_url": "http://localhost:8000",
            "player_name": "Player1",
            "rom_directory": "",
            "retroarch_path": "",
            "cores_directory": "",
            "network_mode": "LAN",
            "retroarch_port": 55556,
        }
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, "r") as f:
                    default_config.update(json.load(f))
            except:
                pass
        return default_config

    def save_config(self):
        self.config["server_url"] = self.settings_frame.entry_url.get()
        self.config["player_name"] = self.settings_frame.entry_name.get()
        self.config["rom_directory"] = self.settings_frame.entry_roms.get()
        self.config["retroarch_path"] = self.settings_frame.entry_ra.get()
        self.config["cores_directory"] = self.settings_frame.entry_cores.get()
        self.config["network_mode"] = self.settings_frame.net_mode_var.get()

        with open(self.config_file, "w") as f:
            json.dump(self.config, f, indent=2)

        messagebox.showinfo("Saved", "Configuration saved!")
        self.load_roms()

    def get_rom_hash(self, rom_path):
        md5 = hashlib.md5()
        with open(rom_path, "rb") as f:
            for chunk in iter(lambda: f.read(4096), b""):
                md5.update(chunk)
        return md5.hexdigest()

    def get_core_for_rom(self, rom_path):
        filename = Path(rom_path).name.lower()
        parent_dir = Path(rom_path).parent.name.lower()

        # For zip files, determine from directory
        if filename.endswith(".zip") or filename.endswith(".7z"):
            if "nes" in parent_dir and "snes" not in parent_dir:
                return "fceumm_libretro"
            elif "snes" in parent_dir or "sfc" in parent_dir:
                return "snes9x_libretro"
            elif any(
                x in parent_dir for x in ["genesis", "megadrive", "mega-drive", "md"]
            ):
                return "picodrive_libretro"
            elif "gba" in parent_dir:
                return "mgba_libretro"
            elif "gameboy" in parent_dir or "gb" in parent_dir:
                if "gba" not in parent_dir:
                    return "gambatte_libretro"
                else:
                    return "mgba_libretro"
            elif "n64" in parent_dir:
                return "mupen64plus_next_libretro"

        # For non-compressed
        ext = Path(rom_path).suffix.lower()
        core_mapping = {
            ".nes": "fceumm_libretro",
            ".snes": "snes9x_libretro",
            ".sfc": "snes9x_libretro",
            ".gen": "genesis_plus_gx_libretro",
            ".md": "genesis_plus_gx_libretro",
            ".gba": "mgba_libretro",
            ".gb": "gambatte_libretro",
            ".n64": "mupen64plus_next_libretro",
        }
        return core_mapping.get(ext, "genesis_plus_gx_libretro")

    def get_system_name_from_core(self, core_name):
        """Convert core name to libretro system name for cover art matching"""
        core_to_system = {
            "fceumm_libretro": "Nintendo - Nintendo Entertainment System",
            "snes9x_libretro": "Nintendo - Super Nintendo Entertainment System",
            "genesis_plus_gx_libretro": "Sega - Mega Drive - Genesis",
            "picodrive_libretro": "Sega - Mega Drive - Genesis",
            "mgba_libretro": "Nintendo - Game Boy Advance",
            "gambatte_libretro": "Nintendo - Game Boy",
            "mupen64plus_next_libretro": "Nintendo - Nintendo 64",
        }
        return core_to_system.get(core_name, "Sega - Mega Drive - Genesis")

    def get_cover_path(self, rom_name, system_name):
        """Get local path for cover art"""
        # Remove extension and sanitize name
        base_name = Path(rom_name).stem
        safe_name = "".join(c for c in base_name if c.isalnum() or c in " -_").strip()
        safe_system = "".join(
            c for c in system_name if c.isalnum() or c in " -_"
        ).strip()

        return os.path.join(self.assets_dir, f"{safe_system}_{safe_name}.png")

    def load_libretro_games_list(self):
        """Load libretro games list from text file for fast local matching"""
        try:
            if os.path.exists("libretrolist.txt"):
                with open("libretrolist.txt", "r", encoding="utf-8") as f:
                    self.libretro_games_list = [
                        line.strip() for line in f if line.strip()
                    ]
                print(
                    f"Loaded {len(self.libretro_games_list)} game names from libretrolist.txt"
                )
            else:
                print("libretrolist.txt not found - will use online matching only")
                self.libretro_games_list = []
        except Exception as e:
            print(f"Error loading libretrolist.txt: {e}")
            self.libretro_games_list = []

    def download_cover_art(self, rom_name, system_name):
        """Download cover art from libretro thumbnails with local list verification"""
        cover_path = self.get_cover_path(rom_name, system_name)

        # Check if already exists
        if os.path.exists(cover_path):
            return cover_path

        # Generate all possible name variants
        name_variants = self.generate_rom_name_variants(rom_name)

        print(f"Searching cover art for: {rom_name}")
        print(f"Trying {len(name_variants)} name variants...")

        # First, check against local list to find exact matches
        matching_variants = []
        if self.libretro_games_list:
            for variant in name_variants:
                # Check for exact match in local list
                if variant.lower() in [
                    game.lower() for game in self.libretro_games_list
                ]:
                    matching_variants.append(variant)
                    print(f"✓ Found local match: {variant}")

        # If no local matches found, skip download to save time
        if not matching_variants:
            print(f"✗ No local matches found for: {rom_name} - skipping download")
            return None

        # Only try downloading for variants that have local matches
        import urllib.parse

        encoded_system = urllib.parse.quote(system_name)
        thumb_types = ["Named_Boxarts", "Named_Titles", "Named_Snaps"]

        for thumb_type in thumb_types:
            for variant in matching_variants:
                encoded_rom = urllib.parse.quote(variant)
                url = f"https://thumbnails.libretro.com/{encoded_system}/{thumb_type}/{encoded_rom}.png"

                try:
                    response = requests.get(url, timeout=5)
                    if response.status_code == 200:
                        # Save the image
                        with open(cover_path, "wb") as f:
                            f.write(response.content)
                        print(
                            f"✓ Downloaded cover art: {rom_name} -> {variant} from {thumb_type}"
                        )
                        return cover_path
                except Exception as e:
                    # Don't print every failed attempt to avoid spam
                    pass

        print(
            f"✗ No cover art downloaded for: {rom_name} (local matches found but download failed)"
        )
        return None

    def load_cover_image(self, rom_name, system_name):
        """Load cover image into PIL Image object"""
        # Check cache first
        cache_key = f"{system_name}_{rom_name}"
        if cache_key in self.cover_cache:
            return self.cover_cache[cache_key]

        cover_path = self.get_cover_path(rom_name, system_name)

        # Try to load existing cover
        if os.path.exists(cover_path):
            try:
                img = Image.open(cover_path)
                img = img.resize((60, 60), Image.Resampling.LANCZOS)
                self.cover_cache[cache_key] = img
                return img
            except Exception as e:
                print(f"Error loading cover: {e}")

        return None

    def generate_rom_name_variants(self, rom_name):
        """Generate different variations of ROM name to try for matching"""
        rom_base = Path(rom_name).stem

        variants = []

        # Original name
        variants.append(rom_base)

        # Remove leading numbers and punctuation (e.g., "688 Attack Sub" -> "Attack Sub")
        cleaned = rom_base.lstrip("0123456789 -_.'\"")
        if cleaned != rom_base:
            variants.append(cleaned)

        # Remove possessives and special characters (e.g., "7-Up's Cool Spot" -> "Cool Spot")
        import re

        # Remove things like "7-Up's", "Nintendo's", etc.
        no_possessive = re.sub(
            r"^[\d\w]+-?[\w]*'s\s+", "", rom_base, flags=re.IGNORECASE
        )
        if no_possessive != rom_base:
            variants.append(no_possessive)

        # Remove all special characters except spaces
        alphanumeric = re.sub(r"[^a-zA-Z0-9\s]", "", rom_base)
        if alphanumeric != rom_base:
            variants.append(alphanumeric)

        # Try with common region tags
        regions = [
            "(USA)",
            "(Japan)",
            "(Europe)",
            "(World)",
            "(USA, Europe)",
            "(En,Fr,De)",
            "(En)",
            "(Rev A)",
            "(Rev B)",
            "(Rev 1)",
        ]

        for variant in list(variants):
            for region in regions:
                variants.append(f"{variant} {region}")

        # Remove duplicates while preserving order
        seen = set()
        unique_variants = []
        for v in variants:
            if v and v not in seen:
                seen.add(v)
                unique_variants.append(v)

        return unique_variants

    def load_roms(self):
        rom_dir = self.config["rom_directory"]
        if not rom_dir or not os.path.exists(rom_dir):
            return

        self.roms = []
        exts = [".nes", ".snes", ".sfc", ".gen", ".md", ".gba", ".n64", ".zip", ".7z"]

        for file in os.listdir(rom_dir):
            if any(file.lower().endswith(e) for e in exts):
                path = os.path.join(rom_dir, file)
                try:
                    self.roms.append(
                        {
                            "name": file,
                            "path": path,
                            "hash": self.get_rom_hash(path),
                            "core": self.get_core_for_rom(path),
                        }
                    )
                except Exception as e:
                    print(f"Error loading {file}: {e}")

        # Sort ROMs alphabetically for consistent pagination
        self.roms.sort(key=lambda x: x["name"].lower())

        self.host_frame.update_rom_list(self.roms, page=1)
        print(f"Loaded {len(self.roms)} ROMs")

    def get_ip_address(self):
        if self.config["network_mode"] == "WAN":
            try:
                return requests.get(
                    "https://api.ipify.org?format=json", timeout=5
                ).json()["ip"]
            except:
                messagebox.showerror("Error", "Failed to get WAN IP")
                return None
        else:
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.connect(("8.8.8.8", 80))
                ip = s.getsockname()[0]
                s.close()
                return ip
            except:
                return "127.0.0.1"

    # --- NETWORKING ---
    def connect_to_server(self):
        url = self.config["server_url"]
        ws_url = url.replace("http://", "ws://").replace("https://", "wss://")

        if self.ws:
            try:
                self.ws.close()
            except:
                pass

        self.status_label.configure(text="Connecting...", text_color="orange")

        try:
            self.ws = websocket.WebSocketApp(
                f"{ws_url}/ws/client_{id(self)}",
                on_open=self.on_ws_open,
                on_message=self.on_ws_message,
                on_error=self.on_ws_error,
                on_close=self.on_ws_close,
            )
            self.ws_thread = threading.Thread(target=self.ws.run_forever, daemon=True)
            self.ws_thread.start()
        except Exception as e:
            self.status_label.configure(text="Error", text_color="red")
            messagebox.showerror("Conn Error", str(e))

    def on_ws_open(self, ws):
        print("WebSocket connected!")
        self.after(0, self._update_ui_connected)

    def _update_ui_connected(self):
        self.connect_btn.configure(state="disabled", text="Connected", fg_color="gray")
        self.status_label.configure(text="Online", text_color="#00FF00")

    def on_ws_message(self, ws, message):
        print(f"WS Message received: {message}")
        data = json.loads(message)

        if data["type"] == "lobby_list":
            self.after(
                0, lambda d=data: self.join_frame.update_lobby_list(d["lobbies"])
            )
        elif data["type"] == "start_game_host":
            # Check if this message is for us
            if data.get("lobby_id") == self.my_lobby_id:
                print(f"Received start_game_host for my lobby: {self.my_lobby_id}")
                self.after(0, lambda d=data: self.handle_start_host(d))
            else:
                print(
                    f"Ignoring start_game_host for lobby {data.get('lobby_id')} (not mine: {self.my_lobby_id})"
                )

    def on_ws_error(self, ws, error):
        print(f"WS Error: {error}")

    def on_ws_close(self, ws, *args):
        print("WebSocket closed")
        self.after(0, self._update_ui_disconnected)

    def _update_ui_disconnected(self):
        self.connect_btn.configure(
            state="normal", text="Connect to Server", fg_color="green"
        )
        self.status_label.configure(text="Disconnected", text_color="red")

    def create_lobby(self, rom_data):
        host_ip = self.get_ip_address()
        if not host_ip:
            return

        self.current_hosted_rom = rom_data

        payload = {
            "player_name": self.config["player_name"],
            "game_name": rom_data["name"],
            "rom_hash": rom_data["hash"],
            "core": rom_data["core"],
            "host_ip": host_ip,
            "port": self.config["retroarch_port"],
            "network_mode": self.config["network_mode"],
        }

        try:
            r = requests.post(f"{self.config['server_url']}/lobby/create", json=payload)
            if r.status_code == 200:
                result = r.json()
                self.my_lobby_id = result["lobby_id"]
                print(f"Created lobby with ID: {self.my_lobby_id}")
                messagebox.showinfo(
                    "Lobby Created",
                    f"Lobby created!\nWaiting for players on {host_ip}\nLobby ID: {self.my_lobby_id}",
                )
            else:
                messagebox.showerror("Error", "Failed to create lobby")
        except Exception as e:
            messagebox.showerror("Error", str(e))

    def refresh_lobbies(self):
        try:
            r = requests.get(f"{self.config['server_url']}/lobby/list")
            if r.status_code == 200:
                lobbies = r.json()["lobbies"]
                self.join_frame.update_lobby_list(lobbies)
        except Exception as e:
            print(f"Error refreshing lobbies: {e}")

    def join_lobby_action(self, lobby_data):
        # Find matching ROM
        matching = next(
            (r for r in self.roms if r["hash"] == lobby_data["rom_hash"]), None
        )
        if not matching:
            messagebox.showerror(
                "Missing ROM", "You don't have the exact ROM file for this game."
            )
            return

        payload = {
            "player_name": self.config["player_name"],
            "lobby_id": lobby_data["id"],
            "rom_hash": matching["hash"],
        }

        print(f"Joining lobby {lobby_data['id']}...")

        try:
            r = requests.post(f"{self.config['server_url']}/lobby/join", json=payload)
            if r.status_code == 200:
                res = r.json()
                print(f"Join successful! Connection info: {res['connection_info']}")

                # Show status message
                messagebox.showinfo("Joining", "Waiting for host to start game...")

                # Launch client in thread after delay
                threading.Thread(
                    target=self.launch_retroarch_client,
                    args=(matching, res["connection_info"]),
                    daemon=True,
                ).start()
            else:
                error_msg = r.json().get("error", "Unknown error")
                messagebox.showerror("Error", error_msg)
        except Exception as e:
            messagebox.showerror("Error", str(e))

    def handle_start_host(self, data):
        print(f"handle_start_host called with data: {data}")
        messagebox.showinfo("Start", f"{data['client_name']} joined! Starting game...")

        if self.current_hosted_rom:
            print(f"Launching RetroArch as HOST...")
            self.launch_retroarch_host(self.current_hosted_rom)

            # Cleanup lobby on server after delay
            def cleanup():
                try:
                    requests.delete(
                        f"{self.config['server_url']}/lobby/{self.my_lobby_id}"
                    )
                    print(f"Deleted lobby {self.my_lobby_id}")
                except Exception as e:
                    print(f"Error deleting lobby: {e}")
                self.my_lobby_id = None
                self.current_hosted_rom = None

            threading.Timer(2.0, cleanup).start()
        else:
            print("ERROR: current_hosted_rom is None!")

    def launch_retroarch_host(self, rom_data):
        print("[HOST] Launching as host...")
        self._launch_ra(rom_data, ["-H", "--port", str(self.config["retroarch_port"])])

    def launch_retroarch_client(self, rom_data, conn_info):
        print("[CLIENT] Waiting 2 seconds for host to start...")
        import time

        time.sleep(2)
        print(f"[CLIENT] Connecting to {conn_info['host_ip']}:{conn_info['port']}")
        self._launch_ra(rom_data, ["-C", f"{conn_info['host_ip']}|{conn_info['port']}"])

    def _launch_ra(self, rom_data, args):
        ra_path = self.config["retroarch_path"]

        # Determine Core Extension based on OS
        system = platform.system()
        if system == "Windows":
            ext = ".dll"
        elif system == "Darwin":
            ext = ".dylib"
        else:
            ext = ".so"

        # Try to find the core file
        core_name = rom_data["core"]
        possible_names = [
            f"{core_name}{ext}",
        ]

        core_path = None
        for name in possible_names:
            test_path = os.path.join(self.config["cores_directory"], name)
            if os.path.exists(test_path):
                core_path = test_path
                break

        # Validation
        if not os.path.exists(ra_path):
            messagebox.showerror(
                "Launch Error", f"RetroArch executable not found at:\n{ra_path}"
            )
            return

        if not core_path:
            messagebox.showerror(
                "Launch Error",
                f"Core not found for '{core_name}' in:\n{self.config['cores_directory']}\n\n"
                f"Expected: {possible_names[0]}",
            )
            return

        # Construct Command
        cmd = [ra_path, "-L", core_path, rom_data["path"]] + args

        print("-" * 50)
        print(f"LAUNCHING RETROARCH:")
        print(f"CMD: {' '.join(cmd)}")
        print(f"CWD: {os.path.dirname(ra_path)}")
        print("-" * 50)

        try:
            subprocess.Popen(cmd, cwd=os.path.dirname(ra_path))
        except Exception as e:
            messagebox.showerror(
                "Launch Error", f"Failed to start RetroArch:\n{str(e)}"
            )


# --- SUB-FRAMES FOR UI ---


class HostFrame(ctk.CTkFrame):
    def __init__(self, master):
        super().__init__(master)

        ctk.CTkLabel(self, text="My Library", font=("Arial", 24, "bold")).pack(
            pady=10, padx=20, anchor="w"
        )

        # Search and Download Controls
        controls_frame = ctk.CTkFrame(self, fg_color="transparent")
        controls_frame.pack(fill="x", padx=20, pady=5)

        self.search_var = ctk.StringVar()
        self.search_var.trace("w", self.filter_list)
        ctk.CTkEntry(
            controls_frame,
            textvariable=self.search_var,
            placeholder_text="Search ROMs...",
        ).pack(side="left", fill="x", expand=True, padx=(0, 10))

        ctk.CTkButton(
            controls_frame,
            text="Download Cover Art",
            command=self.download_all_cover_art,
            fg_color="orange",
        ).pack(side="right")

        # Alphabet Filter Bar
        self.alphabet_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.alphabet_frame.pack(fill="x", padx=20, pady=5)

        self.selected_letter = ctk.StringVar(value="ALL")

        # "ALL" button
        all_btn = ctk.CTkButton(
            self.alphabet_frame,
            text="ALL",
            width=30,
            height=25,
            command=lambda: self.select_letter("ALL"),
        )
        all_btn.pack(side="left", padx=2)

        # Alphabet buttons A-Z
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            btn = ctk.CTkButton(
                self.alphabet_frame,
                text=letter,
                width=25,
                height=25,
                command=lambda l=letter: self.select_letter(l),
            )
            btn.pack(side="left", padx=1)

        # Scrollable Area
        self.scroll = ctk.CTkScrollableFrame(self)
        self.scroll.pack(fill="both", expand=True, padx=20, pady=10)

        # Pagination Controls
        self.pagination_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.pagination_frame.pack(fill="x", padx=20, pady=5)

        self.page_size = 20
        self.current_page = 1
        self.total_pages = 1
        self.filtered_roms = []

        # Pagination buttons
        self.prev_btn = ctk.CTkButton(
            self.pagination_frame, text="← Previous", width=100, command=self.prev_page
        )
        self.prev_btn.pack(side="left", padx=5)

        self.page_label = ctk.CTkLabel(self.pagination_frame, text="Page 1 of 1")
        self.page_label.pack(side="left", padx=20)

        self.next_btn = ctk.CTkButton(
            self.pagination_frame, text="Next →", width=100, command=self.next_page
        )
        self.next_btn.pack(side="left", padx=5)

        self.all_roms = []

    def select_letter(self, letter):
        self.selected_letter.set(letter)
        self.current_page = 1  # Reset to first page when changing letter filter
        self.filter_list()

    def update_rom_list(self, roms, page=1):
        self.all_roms = roms
        self.current_page = page
        self.filter_list()

    def filter_list(self, *args):
        for widget in self.scroll.winfo_children():
            widget.destroy()

        search = self.search_var.get().lower()
        selected_letter = self.selected_letter.get()

        # Filter ROMs based on search and alphabet
        self.filtered_roms = []
        for rom in self.all_roms:
            rom_name = rom["name"].lower()

            # Check search filter
            if search and search not in rom_name:
                continue

            # Check alphabet filter
            if selected_letter != "ALL":
                # Get first character that's a letter
                first_char = None
                for char in rom_name:
                    if char.isalpha():
                        first_char = char.upper()
                        break

                if first_char != selected_letter:
                    continue

            self.filtered_roms.append(rom)

        # Calculate pagination
        self.total_pages = max(
            1, (len(self.filtered_roms) + self.page_size - 1) // self.page_size
        )
        self.current_page = min(self.current_page, self.total_pages)

        # Update pagination controls
        self.page_label.configure(
            text=f"Page {self.current_page} of {self.total_pages}"
        )
        self.prev_btn.configure(state="normal" if self.current_page > 1 else "disabled")
        self.next_btn.configure(
            state="normal" if self.current_page < self.total_pages else "disabled"
        )

        # Get current page ROMs
        start_idx = (self.current_page - 1) * self.page_size
        end_idx = start_idx + self.page_size
        page_roms = self.filtered_roms[start_idx:end_idx]

        # Create ROM cards for current page
        for rom in page_roms:
            self.create_rom_card(rom)

    def prev_page(self):
        if self.current_page > 1:
            self.current_page -= 1
            self.filter_list()

    def next_page(self):
        if self.current_page < self.total_pages:
            self.current_page += 1
            self.filter_list()

    def download_all_cover_art(self):
        """Download cover art for all ROMs in the current filtered list"""
        if not hasattr(self.master, "roms") or not self.master.roms:
            messagebox.showinfo(
                "Info", "No ROMs found. Please configure ROM directory first."
            )
            return

        # Create progress dialog
        progress_window = ctk.CTkToplevel(self.master)
        progress_window.title("Downloading Cover Art")
        progress_window.geometry("400x150")
        progress_window.transient(self.master)

        # Make sure window is visible before setting grab
        progress_window.after(100, lambda: progress_window.grab_set())

        ctk.CTkLabel(
            progress_window, text="Downloading cover art...", font=("Arial", 14)
        ).pack(pady=20)

        progress_bar = ctk.CTkProgressBar(progress_window, width=300)
        progress_bar.pack(pady=10)
        progress_bar.set(0)

        status_label = ctk.CTkLabel(progress_window, text="Starting...")
        status_label.pack(pady=5)

        def download_worker():
            roms_to_process = (
                self.filtered_roms
                if hasattr(self, "filtered_roms")
                else self.master.roms
            )
            total = len(roms_to_process)
            downloaded = 0

            for i, rom in enumerate(roms_to_process):
                try:
                    # Update status
                    self.master.after(
                        0,
                        lambda r=rom: status_label.configure(
                            text=f"Processing: {r['name'][:30]}..."
                        ),
                    )
                    self.master.after(0, lambda p=i / total: progress_bar.set(p))

                    # Get system name based on core
                    system_name = self.master.get_system_name_from_core(rom["core"])

                    # Download cover art
                    cover_path = self.master.download_cover_art(
                        rom["name"], system_name
                    )
                    if cover_path:
                        downloaded += 1

                except Exception as e:
                    print(f"Error downloading cover for {rom['name']}: {e}")

            # Update final status
            self.master.after(
                0,
                lambda: status_label.configure(
                    text=f"Complete! Downloaded {downloaded}/{total} covers"
                ),
            )
            self.master.after(0, lambda: progress_bar.set(1))
            self.master.after(
                0, lambda: progress_window.after(2000, progress_window.destroy)
            )
            self.master.after(
                0, lambda: self.filter_list()
            )  # Refresh the ROM list to show new covers

        # Start download in background thread
        threading.Thread(target=download_worker, daemon=True).start()

    def create_rom_card(self, rom):
        card = ctk.CTkFrame(
            self.scroll, fg_color="transparent", border_width=1, border_color="gray"
        )
        card.pack(fill="x", pady=5)

        # Cover art frame
        cover_frame = ctk.CTkFrame(card, width=60, height=60, fg_color="gray30")
        cover_frame.pack(side="left", padx=10, pady=10)
        cover_frame.pack_propagate(False)

        # Try to load cover image using the new method
        system_name = self.master.get_system_name_from_core(rom["core"])
        cover_image = self.master.load_cover_image(rom["name"], system_name)

        if cover_image:
            cover_photo = ctk.CTkImage(cover_image, size=(60, 60))
            ctk.CTkLabel(cover_frame, image=cover_photo, text="").place(
                relx=0.5, rely=0.5, anchor="center"
            )
        else:
            # Fallback to game icon if no cover
            ctk.CTkLabel(cover_frame, text="🎮", font=("Arial", 24)).place(
                relx=0.5, rely=0.5, anchor="center"
            )

        # ROM info
        info_frame = ctk.CTkFrame(card, fg_color="transparent")
        info_frame.pack(side="left", fill="both", expand=True, padx=10, pady=10)

        ctk.CTkLabel(
            info_frame, text=rom["name"], font=("Arial", 14, "bold"), anchor="w"
        ).pack(fill="x")
        ctk.CTkLabel(info_frame, text=rom["core"], text_color="gray", anchor="w").pack(
            fill="x"
        )

        btn = ctk.CTkButton(
            card,
            text="HOST",
            width=80,
            command=lambda r=rom: self.master.create_lobby(r),
        ).pack(side="right", padx=10, pady=10)


class JoinFrame(ctk.CTkFrame):
    def __init__(self, master):
        super().__init__(master)

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=20, pady=10)

        ctk.CTkLabel(top, text="Online Lobbies", font=("Arial", 24, "bold")).pack(
            side="left"
        )
        ctk.CTkButton(
            top, text="Refresh", width=100, command=master.refresh_lobbies
        ).pack(side="right")

        self.scroll = ctk.CTkScrollableFrame(self)
        self.scroll.pack(fill="both", expand=True, padx=20, pady=10)

    def update_lobby_list(self, lobbies):
        for widget in self.scroll.winfo_children():
            widget.destroy()

        if not lobbies:
            ctk.CTkLabel(self.scroll, text="No active games found.").pack(pady=20)
            return

        for lobby in lobbies:
            self.create_lobby_card(lobby)

    def create_lobby_card(self, lobby):
        card = ctk.CTkFrame(self.scroll)
        card.pack(fill="x", pady=5)

        # Info
        info = ctk.CTkFrame(card, fg_color="transparent")
        info.pack(side="left", fill="both", expand=True, padx=10, pady=5)

        ctk.CTkLabel(
            info, text=lobby["game_name"], font=("Arial", 16, "bold"), anchor="w"
        ).pack(fill="x")
        ctk.CTkLabel(
            info,
            text=f"Host: {lobby['host_name']} | Mode: {lobby['network_mode']}",
            text_color="gray",
            anchor="w",
        ).pack(fill="x")

        # Action
        ctk.CTkButton(
            card,
            text="JOIN",
            fg_color="orange",
            width=100,
            command=lambda l=lobby: self.master.join_lobby_action(l),
        ).pack(side="right", padx=10, pady=10)


class SettingsFrame(ctk.CTkFrame):
    def __init__(self, master):
        super().__init__(master)

        ctk.CTkLabel(self, text="Settings", font=("Arial", 24, "bold")).pack(
            pady=10, padx=20, anchor="w"
        )

        # Form Container
        form = ctk.CTkFrame(self)
        form.pack(fill="x", padx=20, pady=10)

        def add_entry(label_text, var_val, row):
            ctk.CTkLabel(form, text=label_text).grid(
                row=row, column=0, padx=10, pady=10, sticky="w"
            )
            entry = ctk.CTkEntry(form, width=300)
            entry.insert(0, str(var_val))
            entry.grid(row=row, column=1, padx=10, pady=10, sticky="ew")
            return entry

        def browse(entry, mode="dir"):
            if mode == "dir":
                p = filedialog.askdirectory()
            else:
                p = filedialog.askopenfilename()
            if p:
                entry.delete(0, "end")
                entry.insert(0, p)

        # Fields
        self.entry_url = add_entry("Server URL:", master.config["server_url"], 0)
        self.entry_name = add_entry("Player Name:", master.config["player_name"], 1)

        self.entry_roms = add_entry("ROM Directory:", master.config["rom_directory"], 2)
        ctk.CTkButton(
            form, text="Browse", width=60, command=lambda: browse(self.entry_roms)
        ).grid(row=2, column=2, padx=5)

        self.entry_ra = add_entry("RetroArch Exe:", master.config["retroarch_path"], 3)
        ctk.CTkButton(
            form, text="Browse", width=60, command=lambda: browse(self.entry_ra, "file")
        ).grid(row=3, column=2, padx=5)

        self.entry_cores = add_entry(
            "Cores Directory:", master.config["cores_directory"], 4
        )
        ctk.CTkButton(
            form, text="Browse", width=60, command=lambda: browse(self.entry_cores)
        ).grid(row=4, column=2, padx=5)

        # Network Mode
        ctk.CTkLabel(form, text="Network Mode:").grid(
            row=5, column=0, padx=10, pady=10, sticky="w"
        )
        self.net_mode_var = ctk.StringVar(value=master.config["network_mode"])
        seg = ctk.CTkSegmentedButton(
            form, values=["LAN", "WAN"], variable=self.net_mode_var
        )
        seg.grid(row=5, column=1, sticky="w", padx=10)

        # Save
        ctk.CTkButton(self, text="Save Configuration", command=master.save_config).pack(
            pady=20
        )


if __name__ == "__main__":
    app = RetroArchLobbyApp()
    app.mainloop()
