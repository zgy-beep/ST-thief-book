import os, sys, json, time
import threading
ROOT = os.environ.get('ST_THIEF_REPO', os.getcwd())
sys.path.insert(0, os.path.join(ROOT, 'src'))
from desktop_bar.ws_server import SimpleWebSocketServer
if os.environ.get('ST_THIEF_LEGACY_SERVER') == '1':
    # 模拟升级前的旧桌面端：hello_ok 不带协议版本（按 0 协商）。
    SimpleWebSocketServer.PROTOCOL_VERSION = 0
elif os.environ.get('ST_THIEF_OLD_PROTOCOL'):
    # 模拟指定旧协议版本（例如 4.10.17 的协议 2）。
    SimpleWebSocketServer.PROTOCOL_VERSION = int(os.environ['ST_THIEF_OLD_PROTOCOL'])
try:
    sys.stdin.reconfigure(encoding='utf-8', errors='replace')
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

_PRINT_LOCK = threading.Lock()


def emit(line):
    # 多个线程（连接线程的 on_msg / select 循环）共享 stdout，必须整行原子输出。
    with _PRINT_LOCK:
        try:
            sys.stdout.write(str(line) + '\n')
            sys.stdout.flush()
        except Exception:
            pass


def on_msg(text, info=None):
    try:
        text = json.loads(text)
    except Exception:
        pass
    emit('MSG ' + json.dumps({'text': text, 'info': info}, ensure_ascii=True))

def on_evt(info):
    emit('EVENT ' + json.dumps(info, ensure_ascii=True))

s = SimpleWebSocketServer('127.0.0.1', 0, on_msg, token='test-token', on_client_event=on_evt)
s.start()
for _ in range(300):
    try:
        p = s.server_sock.getsockname()[1]
        if p:
            break
    except Exception:
        pass
    time.sleep(.01)
emit('PORT ' + str(p))
for line in sys.stdin:
    try:
        data = json.loads(line)
        if data.get('__select'):
            emit('SELECT ' + str(s.select_client(data['__select'])))
        else:
            emit('BROADCAST ' + str(s.broadcast(data)))
    except Exception as e:
        emit('ERR ' + str(e))
