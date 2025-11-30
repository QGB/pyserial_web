# app.py
import sys
import argparse
import threading
import serial
import serial.tools.list_ports
from flask import Flask, render_template_string, request
from flask_socketio import SocketIO, emit

# --- 1. 初始化 Flask 和 SocketIO ---
app = Flask(__name__)
app.config['SECRET_KEY'] = 'secret!'
# 允许所有来源的连接，方便调试。在生产环境中应更严格。
socketio = SocketIO(app, cors_allowed_origins="*")

# 全局变量，用于存储串口对象
ser = None
serial_thread = None
thread_lock = threading.Lock()

# --- 2. 前端页面模板 ---
# 将 HTML, CSS, 和 JavaScript 嵌入到 Python 字符串中
HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Web Serial Monitor</title>
    <style>
        body {
            background-color: #1e1e1e;
            color: #d4d4d4;
            font-family: 'Consolas', 'Monaco', monospace;
            margin: 0;
            display: flex;
            flex-direction: column;
            height: 100vh;
        }
        #header {
            background-color: #333;
            padding: 8px 15px;
            font-size: 14px;
            border-bottom: 1px solid #444;
        }
        #header span {
            margin-right: 20px;
        }
        #terminal {
            flex-grow: 1;
            padding: 15px;
            overflow-y: auto;
            white-space: pre-wrap;
            word-wrap: break-word;
            font-size: 14px;
            line-height: 1.5;
        }
        #terminal .log-time {
            color: #888;
            margin-right: 10px;
        }
        #terminal .log-info {
            color: #569cd6;
        }
        #terminal .log-error {
            color: #f44747;
        }
        #input-area {
            display: flex;
            border-top: 1px solid #444;
        }
        #input-field {
            flex-grow: 1;
            background-color: #1e1e1e;
            color: #d4d4d4;
            border: none;
            padding: 10px;
            font-family: inherit;
            font-size: 14px;
        }
        #input-field:focus {
            outline: none;
        }
        #send-button {
            background-color: #0e639c;
            color: white;
            border: none;
            padding: 0 20px;
            cursor: pointer;
        }
        #send-button:hover {
            background-color: #1177bb;
        }
        .connection-controls {
            display: flex;
            align-items: center;
            gap: 10px;
        }
        .connection-controls select, .connection-controls input, .connection-controls button {
            padding: 5px;
            background-color: #3c3c3c;
            color: #f0f0f0;
            border: 1px solid #555;
            border-radius: 3px;
        }
        .connection-controls button { cursor: pointer; }
        .connection-controls button:hover { background-color: #555; }
    </style>
</head>
<body>
    <div id="header">
        <div class="connection-controls">
            <select id="port-select"><option>选择端口</option></select>
            <select id="baudrate-select">
                <option value="9600">9600</option>
                <option value="19200">19200</option>
                <option value="38400">38400</option>
                <option value="57600">57600</option>
                <option value="115200" selected>115200</option>
            </select>
            <button id="connect-button">连接</button>
            <button id="disconnect-button" style="display: none;">断开</button>
        </div>
        <span id="status">状态: <strong style="color: #f44747;">未连接</strong></span>
    </div>
    <div id="terminal"></div>
    <div id="input-area">
        <input type="text" id="input-field" placeholder="输入要发送的数据..." autocomplete="off">
        <button id="send-button">发送</button>
    </div>

    <!-- 引入 socket.io 客户端库 -->
    <script src="https://cdn.socket.io/4.7.5/socket.io.min.js"></script>
    <script>
        document.addEventListener('DOMContentLoaded', (event) => {
            const terminal = document.getElementById('terminal');
            const inputField = document.getElementById('input-field');
            const sendButton = document.getElementById('send-button');
            
            const portSelect = document.getElementById('port-select');
            const baudSelect = document.getElementById('baudrate-select');
            const connectBtn = document.getElementById('connect-button');
            const disconnectBtn = document.getElementById('disconnect-button');
            const statusEl = document.getElementById('status');

            // 连接到服务器的 Socket.IO
            const socket = io({ autoConnect: false });

            function log(message, type = 'data') {
                const time = new Date().toLocaleTimeString();
                const logEntry = document.createElement('div');
                
                if (type === 'clear') {
                    terminal.innerHTML = '';
                    return;
                }

                logEntry.classList.add(`log-${type}`);
                logEntry.innerHTML = `<span class="log-time">${time}</span>`;
                
                const messageSpan = document.createElement('span');
                messageSpan.textContent = message;
                logEntry.appendChild(messageSpan);

                terminal.appendChild(logEntry);
                // 自动滚动到底部
                terminal.scrollTop = terminal.scrollHeight;
            }

            function updateConnectionState(isConnected, port, baudrate) {
                if (isConnected) {
                    statusEl.innerHTML = `状态: <strong style="color: lightgreen;">已连接</strong> 到 ${port}@${baudrate}`;
                    connectBtn.style.display = 'none';
                    disconnectBtn.style.display = 'inline-block';
                    portSelect.disabled = true;
                    baudSelect.disabled = true;
                } else {
                    statusEl.innerHTML = '状态: <strong style="color: #f44747;">未连接</strong>';
                    connectBtn.style.display = 'inline-block';
                    disconnectBtn.style.display = 'none';
                    portSelect.disabled = false;
                    baudSelect.disabled = false;
                }
            }

            // --- Socket.IO 事件处理 ---
            socket.on('connect', () => {
                console.log('Connected to server!');
                log('已连接到后端服务。', 'info');
                // 连接后立即请求端口列表
                socket.emit('request_port_list');
            });

            socket.on('disconnect', () => {
                console.log('Disconnected from server!');
                log('与后端服务断开连接。', 'error');
                updateConnectionState(false);
            });
            
            socket.on('port_list', (ports) => {
                portSelect.innerHTML = '';
                if (ports.length === 0) {
                    portSelect.add(new Option('未找到串口', ''));
                } else {
                    ports.forEach(port => {
                        portSelect.add(new Option(port, port));
                    });
                }
            });

            // 监听服务器发送的串口数据
            socket.on('serial_data', (data) => {
                console.log('Received serial data:', data.data);
                log(data.data);
            });

            // 监听服务器发送的系统消息
            socket.on('server_message', (msg) => {
                console.log('Server message:', msg.data);
                log(msg.data, msg.type || 'info');
            });

            socket.on('serial_connection_status', (status) => {
                log(status.message, status.success ? 'info' : 'error');
                updateConnectionState(status.success, status.port, status.baudrate);
            });

            // --- 用户输入处理 ---
            function sendData() {
                const data = inputField.value;
                if (data) {
                    // 通过 socket 发送数据到后端
                    socket.emit('serial_write', { data: data });
                    log('> ' + data, 'info'); // 在本地回显发送的数据
                    inputField.value = '';
                }
            }

            sendButton.addEventListener('click', sendData);
            inputField.addEventListener('keydown', (e) => {
                if (e.key === 'Enter') {
                    sendData();
                }
            });
            
            connectBtn.addEventListener('click', () => {
                const port = portSelect.value;
                const baudrate = baudSelect.value;
                if (port && baudrate) {
                    log(`正在连接到 ${port} @ ${baudrate}...`, 'info');
                    socket.emit('connect_serial', { port: port, baudrate: parseInt(baudrate) });
                } else {
                    log('请选择一个有效的串口。', 'error');
                }
            });

            disconnectBtn.addEventListener('click', () => {
                log('正在断开串口连接...', 'info');
                socket.emit('disconnect_serial');
            });

            // 初始连接到服务器
            socket.connect();
            inputField.focus();
        });
    </script>
</body>
</html>
"""

# --- 3. 串口读取后台线程 ---
def read_from_serial():
    """在后台线程中持续读取串口数据并发送到所有客户端"""
    global ser
    while True:
        try:
            # 检查串口是否依然有效且打开
            with thread_lock:
                if not (ser and ser.is_open):
                    break # 串口关闭，退出线程
            
            if ser.in_waiting > 0:
                # 读取一行数据，strip()移除末尾的换行符
                line = ser.readline().decode('utf-8', errors='replace').strip()
                if line:
                    # 使用 socketio.emit 发送数据到所有连接的客户端
                    socketio.emit('serial_data', {'data': line})
                    print(f"Read from serial: {line}")
        except serial.SerialException as e:
            print(f"Serial error: {e}")
            socketio.emit('server_message', {'data': f'串口断开或读取错误: {e}', 'type': 'error'})
            close_serial() # 发生错误时尝试关闭
            break # 退出线程
        except Exception as e:
            print(f"Error reading from serial: {e}")
            break

# --- 4. Flask 路由和 SocketIO 事件处理 ---
@app.route('/')
def index():
    """渲染主页面"""
    return render_template_string(HTML_TEMPLATE)

@socketio.on('connect')
def handle_connect():
    """当客户端连接时调用"""
    client_id = request.sid
    print(f"Client connected: {client_id}")

@socketio.on('disconnect')
def handle_disconnect():
    """当客户端断开连接时调用"""
    print(f"Client disconnected: {request.sid}")

@socketio.on('serial_write')
def handle_serial_write(json_data):
    """处理从客户端发送过来的数据，并写入串口"""
    data_to_write = json_data.get('data', '')
    if ser and ser.is_open:
        try:
            # 在末尾添加换行符，因为很多串口设备是基于行的
            ser.write((data_to_write + '\n').encode('utf-8'))
            print(f"Wrote to serial: {data_to_write}")
        except Exception as e:
            print(f"Error writing to serial: {e}")
            emit('server_message', {'data': f'写入串口时出错: {e}', 'type': 'error'})
    else:
        print("Serial port not available for writing.")
        emit('server_message', {'data': '无法写入，串口未连接。', 'type': 'error'})

@socketio.on('request_port_list')
def handle_request_port_list():
    """返回可用串口列表给客户端"""
    ports = [port.device for port in serial.tools.list_ports.comports()]
    emit('port_list', ports)

def close_serial():
    """关闭串口并停止读取线程"""
    global ser, serial_thread
    with thread_lock:
        if ser and ser.is_open:
            ser.close()
            print(f"Port {ser.port} closed.")
        ser = None
    if serial_thread:
        serial_thread.join() # 等待线程结束
        serial_thread = None

@socketio.on('connect_serial')
def handle_connect_serial(json_data):
    """连接到指定的串口"""
    global ser, serial_thread
    port = json_data.get('port')
    baudrate = json_data.get('baudrate')

    close_serial() # 先关闭任何已打开的连接

    try:
        print(f"Attempting to open {port} at {baudrate} bps")
        ser = serial.Serial(port, baudrate, timeout=1)
        
        # 启动新的读取线程
        serial_thread = threading.Thread(target=read_from_serial)
        serial_thread.daemon = True
        serial_thread.start()

        print(f"Successfully connected to {port}")
        emit('serial_connection_status', {
            'success': True, 
            'message': f'成功连接到串口 {port}',
            'port': port,
            'baudrate': baudrate
        })
    except serial.SerialException as e:
        print(f"Failed to connect to {port}: {e}")
        emit('serial_connection_status', {
            'success': False, 
            'message': f'连接失败: {e}'
        })

@socketio.on('disconnect_serial')
def handle_disconnect_serial():
    """从客户端请求断开串口"""
    port_name = ser.port if ser else "N/A"
    close_serial()
    emit('serial_connection_status', {
        'success': False, 
        'message': f'串口 {port_name} 已断开。'
    })

# --- 5. 主程序入口 ---
def main():
    # 设置命令行参数解析
    parser = argparse.ArgumentParser(description='Web Serial Monitor - 通过网页实时监控串口.')
    parser.add_argument('--host', default='0.0.0.0', help='Web服务器监听的主机地址 (默认: 0.0.0.0)')
    parser.add_argument('--web-port', type=int, default=5000, help='Web服务器监听的端口 (默认: 5000)')
    args = parser.parse_args()

    # 启动 Web 服务器
    print(f"Web服务器已启动，请在浏览器中打开 http://{args.host}:{args.web_port}")
    if args.host == '0.0.0.0':
        print(f"也可以通过 http://127.0.0.1:{args.web_port} 或 http://localhost:{args.web_port} 访问")
    print("按 Ctrl+C 停止服务器。")
    socketio.run(app, host=args.host, port=args.web_port, debug=False)

    # 程序结束时关闭串口
    print("正在关闭串口...")
    close_serial()
    print("程序已退出。")


if __name__ == '__main__':
    main()