import socket
import threading
import os
import struct
import json
import time

# --- Configuration ---
HOST = '0.0.0.0' # Listen on all available interfaces for LAN access
PORT = 55555
FILE_TRANSFER_BUFFER = 4096 # Buffer size for file transfer

# Global data structures
client_info = {}    # {username: client_socket}
client_addresses = {} # {username: (ip, port)}
active_rooms = {'General': set()} # {room_name: {client_socket_set}}
client_room_map = {} # {client_socket: room_name}
active_calls = {}   # {username: (partner_username, ip, port)} # Stores RTVC P2P info

# --- Helper Functions ---

def broadcast_to_room(sender_socket, message, current_room):
    """Sends a message to all connected clients in a specific room."""
    # Ensure the room exists before broadcasting
    if current_room in active_rooms:
        for client in active_rooms[current_room]:
            if client != sender_socket:
                try:
                    client.send(message)
                except Exception as e:
                    # Handle exception if a client is disconnected
                    print(f"Error sending to client in room {current_room}: {e}")
                    # The main handle_client loop will remove the client

def send_private_message(sender_username, recipient_username, content):
    """Sends a private message to a specific recipient."""
    if recipient_username in client_info:
        recipient_socket = client_info[recipient_username]
        try:
            # Send with a special PRIVATE header
            message = f'[PRIVATE]:{sender_username}:{content}'.encode('utf8')
            recipient_socket.send(message)
            return True
        except Exception as e:
            print(f"Error sending private message to {recipient_username}: {e}")
            return False
    return False

def get_active_users():
    """Returns a list of all currently connected usernames."""
    return list(client_info.keys())

def remove_client(client_socket):
    """Removes a disconnected client from all global structures."""
    if client_socket in client_room_map:
        room_name = client_room_map[client_socket]
        
        # 1. Remove from room
        if room_name in active_rooms and client_socket in active_rooms[room_name]:
            active_rooms[room_name].remove(client_socket)
            
        # 2. Find and remove from other maps
        username = None
        for u, s in client_info.items():
            if s == client_socket:
                username = u
                break

        if username:
            del client_info[username]
            if username in client_addresses:
                del client_addresses[username]
            if client_socket in client_room_map:
                del client_room_map[client_socket]

            # 3. Notify everyone of departure
            print(f"Client disconnected: {username}")
            broadcast_to_room(client_socket, f'SERVER: {username} left the chat.'.encode('utf8'), room_name)

            # 4. Handle RTVC termination if user was in a call
            if username in active_calls:
                partner_username, _, _ = active_calls[username]
                if partner_username in client_info:
                    partner_socket = client_info[partner_username]
                    partner_socket.send(f'[CALL_END]:{username}'.encode('utf8'))
                del active_calls[username]
                del active_calls[partner_username]
                print(f"Call between {username} and {partner_username} terminated.")


# --- Core Client Handling Loop ---

def handle_client(client, address):
    """Handles all communication (chat, files, commands) with a single client."""
    
    # 1. Initial Handshake and Room Assignment
    client.send('USERNAME'.encode('utf8'))
    username = client.recv(1024).decode('utf8')
    
    # Handle duplicate username
    if username in client_info:
        client.send('ERROR: Username already taken.'.encode('utf8'))
        client.close()
        return

    # Client is now authenticated
    client_info[username] = client
    
    # Send UDP port (used for RTVC P2P media)
    client.send('RTVC_PORT'.encode('utf8'))
    rtvc_port = int(client.recv(1024).decode('utf8'))
    client_addresses[username] = (address[0], rtvc_port)
    
    # Assign to 'General' room
    default_room = 'General'
    active_rooms[default_room].add(client)
    client_room_map[client] = default_room
    
    print(f"Client connected: {username} from {address}. RTVC Port: {rtvc_port}")
    client.send(f'Connected! You are in the "{default_room}" room.'.encode('utf8'))
    broadcast_to_room(client, f'SERVER: {username} joined the chat.'.encode('utf8'), default_room)

    current_room = default_room

    # 2. Main Communication Loop
    while True:
        try:
            # Check if the client is currently in a file receiving mode (unlikely for server, but good practice)
            # We assume the first thing received is the message/command header
            data = client.recv(FILE_TRANSFER_BUFFER)
            if not data:
                remove_client(client)
                break
                
            decoded_data = data.decode('utf8')

            # --- Command Handling ---
            if decoded_data.startswith('/'):
                parts = decoded_data.split(' ', 2)
                command = parts[0]

                if command == '/list':
                    user_list = ', '.join(get_active_users())
                    client.send(f'[USERS]:{user_list}'.encode('utf8'))
                
                elif command == '/rooms':
                    room_list = ', '.join(active_rooms.keys())
                    client.send(f'[ROOMS]:{room_list}'.encode('utf8'))

                elif command == '/join' and len(parts) == 2:
                    new_room = parts[1].strip()
                    if new_room in active_rooms:
                        # Move client
                        active_rooms[current_room].remove(client)
                        broadcast_to_room(client, f'SERVER: {username} left the room.'.encode('utf8'), current_room)

                        active_rooms[new_room].add(client)
                        client_room_map[client] = new_room
                        current_room = new_room
                        
                        client.send(f'SERVER: You joined the room "{new_room}".'.encode('utf8'))
                        broadcast_to_room(client, f'SERVER: {username} joined the room.'.encode('utf8'), current_room)
                    else:
                        client.send(f'SERVER: Room "{new_room}" does not exist.'.encode('utf8'))

                elif command == '/create' and len(parts) == 2:
                    new_room = parts[1].strip()
                    if new_room not in active_rooms:
                        active_rooms[new_room] = set()
                        print(f"Room created: {new_room}")
                        # Automatically join the new room
                        if client in active_rooms[current_room]:
                            active_rooms[current_room].remove(client)
                            broadcast_to_room(client, f'SERVER: {username} left the room.'.encode('utf8'), current_room)

                        active_rooms[new_room].add(client)
                        client_room_map[client] = new_room
                        current_room = new_room
                        
                        client.send(f'SERVER: Room "{new_room}" created and joined.'.encode('utf8'))
                        broadcast_to_room(client, f'SERVER: {username} joined the room.'.encode('utf8'), current_room)
                    else:
                        client.send(f'SERVER: Room "{new_room}" already exists. Use /join.'.encode('utf8'))

                elif command == '/leave':
                    if current_room != default_room:
                        new_room = default_room
                        # Move client
                        active_rooms[current_room].remove(client)
                        broadcast_to_room(client, f'SERVER: {username} left the room.'.encode('utf8'), current_room)
                        
                        active_rooms[new_room].add(client)
                        client_room_map[client] = new_room
                        current_room = new_room

                        client.send(f'SERVER: You left the room and rejoined "{new_room}".'.encode('utf8'))
                        broadcast_to_room(client, f'SERVER: {username} joined the room.'.encode('utf8'), current_room)
                    else:
                        client.send(f'SERVER: You are already in the default room "{default_room}".'.encode('utf8'))
                
                elif command == '/msg' and len(parts) == 3:
                    recipient = parts[1]
                    content = parts[2]
                    if not send_private_message(username, recipient, content):
                        client.send(f'SERVER: Could not send message. User "{recipient}" not found or disconnected.'.encode('utf8'))
                    else:
                        client.send(f'[PRIVATE MSG sent to {recipient}]: {content}'.encode('utf8'))

                # --- RTVC Commands ---
                elif command == '/call' and len(parts) == 2:
                    partner_name = parts[1]
                    if partner_name not in client_info or partner_name == username:
                        client.send('SERVER: Invalid user for calling.'.encode('utf8'))
                    elif partner_name in active_calls or username in active_calls:
                        client.send('SERVER: You or partner are already in a call.'.encode('utf8'))
                    else:
                        # Send CALL_REQ to partner
                        partner_socket = client_info[partner_name]
                        # Send the request to the partner
                        partner_socket.send(f'[CALL_REQ]:{username}'.encode('utf8'))
                        client.send(f'SERVER: Call request sent to {partner_name}. Waiting for acceptance...'.encode('utf8'))

                elif command == '/accept' and len(parts) == 2:
                    partner_name = parts[1]
                    if partner_name not in client_info or partner_name == username:
                        client.send('SERVER: Invalid user for accepting call.'.encode('utf8'))
                    elif partner_name in active_calls or username in active_calls:
                        client.send('SERVER: You or partner are already in a call.'.encode('utf8'))
                    else:
                        # 1. Get RTVC info for both parties
                        partner_ip, partner_rtvc_port = client_addresses.get(partner_name)
                        my_ip, my_rtvc_port = client_addresses.get(username)

                        # 2. Establish call state on server
                        active_calls[username] = (partner_name, partner_ip, partner_rtvc_port)
                        active_calls[partner_name] = (username, my_ip, my_rtvc_port)
                        
                        # 3. Send acceptance/P2P connection info to both
                        partner_socket = client_info[partner_name]
                        
                        # Tell partner my P2P info
                        info_to_partner = json.dumps({'partner_ip': my_ip, 'partner_port': my_rtvc_port})
                        partner_socket.send(f'[CALL_ACK]:{username}:{info_to_partner}'.encode('utf8'))

                        # Tell me partner's P2P info
                        info_to_me = json.dumps({'partner_ip': partner_ip, 'partner_port': partner_rtvc_port})
                        client.send(f'[CALL_ACK]:{partner_name}:{info_to_me}'.encode('utf8'))
                        
                        print(f"RTVC Call established between {username} and {partner_name}")

                elif command == '/end':
                    if username in active_calls:
                        partner_name, _, _ = active_calls[username]
                        
                        # 1. Notify partner
                        if partner_name in client_info:
                            partner_socket = client_info[partner_name]
                            partner_socket.send(f'[CALL_END]:{username}'.encode('utf8'))
                        
                        # 2. Clear state on server
                        del active_calls[username]
                        if partner_name in active_calls:
                            del active_calls[partner_name]
                        
                        client.send(f'SERVER: Call ended.'.encode('utf8'))
                        print(f"RTVC Call between {username} and {partner_name} terminated.")
                    else:
                        client.send('SERVER: Not currently in a call.'.encode('utf8'))

                # --- File Transfer Command ---
                elif command == '/sendfile' and len(parts) == 2:
                    # This command is handled by the client sending the file header directly
                    # We'll process it when we receive the actual file header
                    pass

                else:
                    client.send('SERVER: Unknown command or invalid format.'.encode('utf8'))

            # --- File Transfer Header ---
            elif decoded_data.startswith('[FILE_HEADER]:'):
                # The server receives the file header first
                try:
                    _, filename_encoded, filesize_str = decoded_data.split(':', 2)
                    filesize = int(filesize_str)
                    
                    # Re-encode header to broadcast to others in the room
                    broadcast_header = f'[FILE_HEADER]:{username}:{filename_encoded}:{filesize_str}'.encode('utf8')
                    
                    # Broadcast the header to everyone else in the room
                    for c in active_rooms.get(current_room, set()):
                        if c != client:
                            c.send(broadcast_header)
                    
                    # Now receive the file content chunk by chunk and relay it
                    bytes_received = 0
                    while bytes_received < filesize:
                        # Calculate remaining bytes
                        remaining = filesize - bytes_received
                        chunk_size = min(FILE_TRANSFER_BUFFER, remaining)
                        
                        chunk = client.recv(chunk_size)
                        if not chunk:
                            break
                        
                        # Relay the chunk to all recipients
                        for c in active_rooms.get(current_room, set()):
                            if c != client:
                                c.sendall(chunk)
                                
                        bytes_received += len(chunk)
                    
                    if bytes_received == filesize:
                        print(f"File '{filename_encoded}' ({filesize} bytes) relayed from {username} in room {current_room}.")
                        broadcast_to_room(client, f'SERVER: {username} finished sending file "{filename_encoded}".'.encode('utf8'), current_room)
                    else:
                        print(f"File transfer incomplete for '{filename_encoded}'. Expected {filesize}, got {bytes_received}")
                        broadcast_to_room(client, f'SERVER: File transfer from {username} was incomplete.'.encode('utf8'), current_room)

                except Exception as e:
                    print(f"Error during file relay: {e}")
                    broadcast_to_room(client, f'SERVER: File transfer failed from {username}.'.encode('utf8'), current_room)
                    
            # --- Regular Message Broadcast ---
            else:
                full_message = data
                print(f"[{current_room}] {full_message.decode('utf8')}")
                # Broadcast the message to all others in the room
                broadcast_to_room(client, full_message, current_room)

        except ConnectionResetError:
            remove_client(client)
            break
        except Exception as e:
            print(f"General error in handle_client for {username}: {e}")
            remove_client(client)
            break

# --- Main Server Initialization ---

def receive_connections():
    """Main function to listen for and accept new connections."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        server.bind((HOST, PORT))
        server.listen()
        print("--- LAN Chat Server Started ---")
        print(f"Listening on all interfaces ({HOST}) on port {PORT}")
        print("Waiting for connections...")

        # Initialize default room if it doesn't exist
        if 'General' not in active_rooms:
            active_rooms['General'] = set()
            
        while True:
            # Accept a new connection
            client, address = server.accept()
            print(f"New connection accepted from {address}")
            
            # Start a new thread for this client
            thread = threading.Thread(target=handle_client, args=(client, address))
            thread.start()

    except Exception as e:
        print(f"Server error: {e}")
    finally:
        server.close()

if __name__ == '__main__':
    receive_connections()