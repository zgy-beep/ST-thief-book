import os, sys, json, time
ROOT = os.environ.get('ST_THIEF_REPO', os.getcwd())
sys.path.insert(0, os.path.join(ROOT, 'src'))
from desktop_bar.ws_server import SimpleWebSocketServer
try:
    sys.stdin.reconfigure(encoding='utf-8', errors='replace')
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

def on_msg(text, info=None):
    try:
        text = json.loads(text)
    except Exception:
        pass
    print('MSG ' + json.dumps({'text': text, 'info': info}, ensure_ascii=True), flush=True)

def on_evt(info):
    print('EVENT ' + json.dumps(info, ensure_ascii=True), flush=True)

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
print('PORT ' + str(p), flush=True)
for line in sys.stdin:
    try:
        data = json.loads(line)
        if data.get('__select'):
            print('SELECT ' + str(s.select_client(data['__select'])), flush=True)
        else:
            print('BROADCAST ' + str(s.broadcast(data)), flush=True)
    except Exception as e:
        print('ERR ' + str(e), flush=True)
