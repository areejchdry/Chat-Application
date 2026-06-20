import socket
import threading
import os
import struct
import json
import time
import sys
import numpy as np

# RTVC Dependencies (Must be installed: pip install PyAudio opencv-python numpy)
try:
    import pyaudio
    import cv2
except ImportError:
    print("Warning: PyAudio and OpenCV are required for RTVC features. Install them with:")
    print("pip install PyAudio opencv-python numpy")
    # Set flags to disable RTVC features if import fails
    PYAUDIO_AVAILABLE = False
    OPENCV_AVAILABLE = False
else:
    PYAUDIO_AVAILABLE = True
    OPENCV_AVAILABLE = True

# --- Configuration ---
# Set the Server's LAN IP address here (e.g., '192.168.1.100')
HOST = '192.168.0.8' # Change this to the server's IP for LAN use
PORT = 55555
RTVC_UDP_PORT = 50000 # Fixed port for P2P media streaming
FILE_TRANSFER_BUFFER = 4096

# RTVC Audio Config
CHUNK = 1024
FORMAT = pyaudio.paInt16
CHANNELS = 1
RATE = 44100
# RTVC Video Config
FRAME_WIDTH = 320
FRAME_HEIGHT = 240
VIDEO_QUALITY = 50 # JPEG compression quality (0-100)

# --- Global State ---
USERNAME = ""
CURRENT_ROOM = ""
client_socket = None
rtvc_socket = None

# RTVC State
CALL_ACTIVE = False
CALL_PARTNER = ""
PARTNER_IP = ""
PARTNER_PORT = 0
audio_stream = None
video_capture = None

# --- Helper Functions ---

def display_message(message, color=""):
    """Prints a message with optional color formatting (basic simulation)."""
    # In a real GUI, this would handle text styling
    if color == "PRIVATE":
        print(f"\n\033[95m{message}\033[0m") # Magenta
    elif color == "SERVER":
        print(f"\033[94m{message}\033[0m") # Blue
    elif color == "COMMAND":
        print(f"\033[93m{message}\033[0m") # Yellow
    elif color == "ERROR":
        print(f"\033[91m{message}\033[0m") # Red
    elif color == "CALL":
        print(f"\033[92m{message}\033[0m") # Green
    else:
        print(message)

def setup_rtvc_streams(partner_ip, partner_port):
    """Initializes PyAudio and OpenCV streams."""
    global audio_stream, video_capture, rtvc_socket
    
    if not PYAUDIO_AVAILABLE or not OPENCV_AVAILABLE:
        display_message("RTVC libraries are missing. Cannot start streaming.", "ERROR")
        return False
        
    try:
        # Setup UDP socket for media
        rtvc_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rtvc_socket.bind(('', RTVC_UDP_PORT)) # Bind to the fixed port

        # Setup PyAudio for mic/speaker
        p = pyaudio.PyAudio()
        audio_stream = p.open(format=FORMAT,
                              channels=CHANNELS,
                              rate=RATE,
                              input=True,
                              output=True,
                              frames_per_buffer=CHUNK)

        # Setup OpenCV for video capture
        video_capture = cv2.VideoCapture(0)
        video_capture.set(cv2.CAP_PROP_FRAME_WIDTH, FRAME_WIDTH)
        video_capture.set(cv2.CAP_PROP_FRAME_HEIGHT, FRAME_HEIGHT)
        
        display_message(f"RTVC streams initialized. Streaming to {partner_ip}:{partner_port}", "CALL")
        return True
    except Exception as e:
        display_message(f"Failed to initialize RTVC streams: {e}", "ERROR")
        teardown_rtvc_streams()
        return False

def teardown_rtvc_streams():
    """Closes all PyAudio and OpenCV resources."""
    global audio_stream, video_capture, rtvc_socket, CALL_ACTIVE
    
    CALL_ACTIVE = False
    
    if audio_stream:
        try:
            audio_stream.stop_stream()
            audio_stream.close()
        except: pass
    
    if video_capture:
        try:
            video_capture.release()
            cv2.destroyAllWindows()
        except: pass

    if rtvc_socket:
        try:
            rtvc_socket.close()
        except: pass

def send_rtvc_audio():
    """Thread function to capture mic audio and stream over UDP."""
    while CALL_ACTIVE:
        try:
            audio_data = audio_stream.read(CHUNK, exception_on_overflow=False)
            rtvc_socket.sendto(b'[AUDIO]' + audio_data, (PARTNER_IP, PARTNER_PORT))
        except Exception as e:
            if CALL_ACTIVE:
                print(f"Audio stream error: {e}")
            break

def send_rtvc_video():
    """Thread function to capture camera frames and stream over UDP."""
    while CALL_ACTIVE:
        try:
            ret, frame = video_capture.read()
            if ret:
                # Resize and compress frame to reduce latency
                frame = cv2.resize(frame, (FRAME_WIDTH, FRAME_HEIGHT))
                encode_param = [int(cv2.IMWRITE_JPEG_QUALITY), VIDEO_QUALITY]
                result, encoded_image = cv2.imencode('.jpg', frame, encode_param)
                data = np.array(encoded_image)
                string_data = data.tostring()
                
                # Send frame data
                rtvc_socket.sendto(b'[VIDEO]' + string_data, (PARTNER_IP, PARTNER_PORT))
            
            time.sleep(1 / 30) # Aim for ~30 FPS
        except Exception as e:
            if CALL_ACTIVE:
                print(f"Video stream error: {e}")
            break

def receive_rtvc_media():
    """Thread function to receive audio/video over UDP and play/display."""
    last_audio_time = time.time()
    last_video_time = time.time()

    # Create a separate window for video
    if OPENCV_AVAILABLE:
        cv2.namedWindow(f"Video from {CALL_PARTNER}", cv2.WINDOW_AUTOSIZE)

    while CALL_ACTIVE:
        try:
            # Set a timeout so we can check CALL_ACTIVE state regularly
            rtvc_socket.settimeout(0.5) 
            data, addr = rtvc_socket.recvfrom(65536) # Max UDP packet size
            
            if data.startswith(b'[AUDIO]'):
                audio_stream.write(data[7:])
                last_audio_time = time.time()
            
            elif data.startswith(b'[VIDEO]'):
                # Decode the received JPEG data
                np_data = np.frombuffer(data[7:], dtype=np.uint8)
                frame = cv2.imdecode(np_data, cv2.IMREAD_COLOR)

                if frame is not None and OPENCV_AVAILABLE:
                    cv2.imshow(f"Video from {CALL_PARTNER}", frame)
                    # Handle window closing manually
                    if cv2.waitKey(1) & 0xFF == ord('q'):
                        # Simulate call end if video window is closed
                        client_socket.send('/end'.encode('utf8'))
                        teardown_rtvc_streams()
                        break
                last_video_time = time.time()

            # Check for media timeouts (simple connection status)
            if time.time() - last_audio_time > 5 or time.time() - last_video_time > 5:
                print("Call partner media stream timeout. Connection may be lost.")

        except socket.timeout:
            continue
        except Exception as e:
            if CALL_ACTIVE:
                display_message(f"Media reception error: {e}", "ERROR")
            break
            
    # Clean up after loop termination
    if OPENCV_AVAILABLE:
        cv2.destroyAllWindows()
    teardown_rtvc_streams()


def start_rtvc_session(partner_name, partner_ip, partner_port):
    """Sets up state and starts all RTVC threads."""
    global CALL_ACTIVE, CALL_PARTNER, PARTNER_IP, PARTNER_PORT
    
    if CALL_ACTIVE:
        return
        
    CALL_PARTNER = partner_name
    PARTNER_IP = partner_ip
    PARTNER_PORT = partner_port
    
    if setup_rtvc_streams(partner_ip, partner_port):
        CALL_ACTIVE = True
        
        # Start all streaming threads
        threading.Thread(target=send_rtvc_audio).start()
        threading.Thread(target=send_rtvc_video).start()
        threading.Thread(target=receive_rtvc_media).start()
        
        display_message(f"*** CALL ACTIVE with {CALL_PARTNER} (P2P established) ***", "CALL")
    else:
        display_message("Failed to establish P2P RTVC media streams.", "ERROR")
        # Notify server of failure (optional, for robustness)


def send_file(filepath):
    """Sends a file over the TCP connection."""
    if not os.path.exists(filepath):
        display_message(f"File not found: {filepath}", "ERROR")
        return

    try:
        filename = os.path.basename(filepath)
        filesize = os.path.getsize(filepath)
        
        # 1. Send the file header (tells recipients what to expect)
        filename_encoded = filename
        header = f'[FILE_HEADER]:{filename_encoded}:{filesize}'
        client_socket.send(header.encode('utf8'))
        
        # Wait briefly for server to process the header
        time.sleep(0.1) 

        # 2. Send the file content
        with open(filepath, 'rb') as f:
            bytes_sent = 0
            while bytes_sent < filesize:
                chunk = f.read(FILE_TRANSFER_BUFFER)
                if not chunk:
                    break
                client_socket.sendall(chunk)
                bytes_sent += len(chunk)
                
                # Optional: Show progress
                if filesize > 0:
                    progress = (bytes_sent / filesize) * 100
                    print(f"\rSending: {progress:.1f}%", end="", flush=True)

        print()  # New line after progress
        display_message(f"Successfully sent file: {filename} ({filesize} bytes).", "COMMAND")

    except Exception as e:
        display_message(f"File sending failed: {e}", "ERROR")


# --- Main Client Logic ---

def receive():
    """Continuously receives messages and files from the server."""
    global CURRENT_ROOM, CALL_ACTIVE, CALL_PARTNER, PARTNER_IP, PARTNER_PORT

    while True:
        try:
            # Listen for server messages or commands
            message = client_socket.recv(FILE_TRANSFER_BUFFER).decode('utf8')
            
            # --- Initial Handshake ---
            if message == 'USERNAME':
                client_socket.send(USERNAME.encode('utf8'))
            elif message == 'RTVC_PORT':
                # Send the RTVC UDP port so server can set up P2P calls
                client_socket.send(str(RTVC_UDP_PORT).encode('utf8'))
                
            # --- Command Responses & Special Markers ---
            elif message.startswith('[USERS]:'):
                _, users = message.split(':', 1)
                display_message(f"Active Users: {users}", "SERVER")
            
            elif message.startswith('[ROOMS]:'):
                _, rooms = message.split(':', 1)
                display_message(f"Available Rooms: {rooms}", "SERVER")
                
            elif message.startswith('SERVER:'):
                display_message(message, "SERVER")
                if 'You joined the room' in message:
                    CURRENT_ROOM = message.split('"')[1]

            # --- Private Chat ---
            elif message.startswith('[PRIVATE]:'):
                _, sender, content = message.split(':', 2)
                display_message(f"[PRIVATE MSG from {sender}]: {content}", "PRIVATE")
                
            # --- RTVC Signaling ---
            elif message.startswith('[CALL_REQ]:'):
                _, sender = message.split(':', 1)
                if not CALL_ACTIVE:
                    display_message(f"\n*** INCOMING CALL from {sender}! ***", "CALL")
                    display_message(f"Type: /accept {sender} to answer or /end to reject.", "CALL")
                
            elif message.startswith('[CALL_ACK]:'):
                _, partner_name, info_json = message.split(':', 2)
                info = json.loads(info_json)
                
                # Start the RTVC media stream threads
                start_rtvc_session(partner_name, info['partner_ip'], info['partner_port'])

            elif message.startswith('[CALL_END]:'):
                _, partner = message.split(':', 1)
                if partner == CALL_PARTNER:
                    display_message(f"*** CALL ENDED by {partner} ***", "CALL")
                    teardown_rtvc_streams()
                
            # --- File Receiving Header ---
            elif message.startswith('[FILE_HEADER]:'):
                try:
                    _, sender, filename_encoded, filesize_str = message.split(':', 3)
                    filename = filename_encoded
                    filesize = int(filesize_str)
                    
                    display_message(f"\n*** INCOMING FILE from {sender} in {CURRENT_ROOM}: {filename} ({filesize} bytes) ***", "COMMAND")
                    
                    # Set up directory
                    os.makedirs('received_files', exist_ok=True)
                    save_path = os.path.join('received_files', filename)
                    
                    # Receive the file content
                    bytes_received = 0
                    with open(save_path, 'wb') as f:
                        while bytes_received < filesize:
                            # Calculate bytes remaining to receive
                            remaining_to_receive = filesize - bytes_received
                            # Request only the needed amount, or max buffer size
                            chunk_size = min(FILE_TRANSFER_BUFFER, remaining_to_receive) 
                            
                            chunk = client_socket.recv(chunk_size)
                            if not chunk:
                                # Connection lost or EOF before full file transfer
                                display_message(f"File transfer interrupted for {filename}.", "ERROR")
                                break
                            
                            f.write(chunk)
                            bytes_received += len(chunk)
                            
                            # Optional: Show progress
                            if filesize > 0:
                                progress = (bytes_received / filesize) * 100
                                print(f"\rReceiving: {progress:.1f}%", end="", flush=True)
                        
                        print()  # New line after progress
                    
                    if bytes_received == filesize:
                        display_message(f"File '{filename}' successfully saved to '{save_path}'", "COMMAND")
                    else:
                        display_message(f"File transfer incomplete. Expected {filesize} bytes, received {bytes_received} bytes.", "ERROR")
                        # Delete incomplete file
                        try:
                            os.remove(save_path)
                        except:
                            pass
                        
                except Exception as e:
                    display_message(f"Error receiving file: {e}", "ERROR")
                
            # --- Regular Chat Message ---
            else:
                print(message)

        except ConnectionResetError:
            display_message("Disconnected from server. Press Enter to exit.", "ERROR")
            client_socket.close()
            teardown_rtvc_streams()
            os._exit(0)
        except Exception as e:
            # Handle user disconnecting RTVC or other network errors
            if CALL_ACTIVE:
                teardown_rtvc_streams()
            if str(e) == "[Errno 10054] An existing connection was forcibly closed by the remote host":
                display_message("The server forcibly closed the connection.", "ERROR")
            else:
                display_message(f"An unexpected error occurred: {e}", "ERROR")
            client_socket.close()
            os._exit(0)

def write():
    """Handles user input and sends messages/commands to the server."""
    global CALL_ACTIVE
    
    while True:
        try:
            # Use sys.stdin.readline to handle input while other threads are running
            user_input = sys.stdin.readline().strip()
            
            if not user_input:
                continue

            # --- Command Logic ---
            if user_input.startswith('/'):
                parts = user_input.split(' ', 2)
                command = parts[0]
                
                if command == '/sendfile':
                    if len(parts) == 2:
                        filepath = parts[1].strip()
                        send_file(filepath)
                    else:
                        display_message("Usage: /sendfile <path/to/file>", "ERROR")
                
                elif command == '/list' or command == '/rooms' or command == '/join' or \
                     command == '/leave' or command == '/create' or command == '/msg' or \
                     command == '/call' or command == '/accept':
                    # Send these commands directly to the server for processing
                    client_socket.send(user_input.encode('utf8'))
                
                elif command == '/end':
                    if CALL_ACTIVE:
                        client_socket.send(user_input.encode('utf8'))
                        teardown_rtvc_streams()
                    else:
                        display_message("Not currently in an active call.", "ERROR")
                        
                else:
                    display_message(f"Unknown command: {command}", "ERROR")

            # --- Regular Message ---
            else:
                full_message = f'{USERNAME}: {user_input}'
                client_socket.send(full_message.encode('utf8'))

        except Exception as e:
            # This is typically safe to ignore if the app is shutting down
            if CALL_ACTIVE:
                teardown_rtvc_streams()
            break

# --- Main Initialization ---

if __name__ == '__main__':
    # 1. Get Username
    USERNAME = input("Choose your username: ")
    if not USERNAME:
        print("Username cannot be empty. Exiting.")
        sys.exit(1)
    
    # 2. Connect to Server (TCP Socket)
    client_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        client_socket.connect((HOST, PORT))
    except Exception as e:
        display_message(f"Could not connect to server at {HOST}:{PORT}. Error: {e}", "ERROR")
        sys.exit(1)

    # 3. Start Communication Threads
    display_message("\n--- Connected to Server ---", "SERVER")
    display_message("Available Commands:", "SERVER")
    display_message("  - /list: See active users", "SERVER")
    display_message("  - /rooms: See available chat rooms", "SERVER")
    display_message("  - /join <room>: Join a room (e.g., /join General)", "SERVER")
    display_message("  - /create <room>: Create a new room", "SERVER")
    display_message("  - /msg <user> <msg>: Send a private message (e.g., /msg Bob Hello)", "SERVER")
    display_message("  - /call <user>: Initiate a P2P voice/video call", "SERVER")
    display_message("  - /sendfile <path>: Send a file to the current room", "SERVER")
    display_message("  - /end: Hang up during an active call or reject an incoming call", "SERVER")

    # Start separate threads for receiving and sending
    receive_thread = threading.Thread(target=receive)
    receive_thread.daemon = True # Allows the main program to exit if main thread stops
    receive_thread.start()

    write_thread = threading.Thread(target=write)
    write_thread.daemon = True
    write_thread.start()
    
    # Keep the main thread alive to prevent daemon threads from stopping
    while True:
        time.sleep(1)
        if not receive_thread.is_alive() or not write_thread.is_alive():
            break