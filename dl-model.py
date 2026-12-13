import os, sys, time, threading, urllib.request

# Использование: python dl-model.py <URL> <размер_байт> [каталог] [потоков=4]
# Качает файл многопоточно кусками (Range) в каталог, собирает в <имя из URL>.
if len(sys.argv) < 3:
    print("usage: dl-model.py <URL> <size_bytes> [dir] [threads]")
    raise SystemExit(2)
URL = sys.argv[1]
TARGET = int(sys.argv[2])
DIR = sys.argv[3] if len(sys.argv) > 3 else r'C:\llama\models'
N = int(sys.argv[4]) if len(sys.argv) > 4 else 4
NAME = URL.rstrip('/').rsplit('/', 1)[-1].split('?')[0]

def resolve():
    req = urllib.request.Request(URL, headers={'Range': 'bytes=0-0', 'User-Agent': 'curl/8.9'})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.url

def fetch(i, s, e):
    part = os.path.join(DIR, f'part{i}.bin')
    want = e - s + 1
    last = 0.0
    while True:
        have = os.path.getsize(part) if os.path.exists(part) else 0
        if have >= want:
            print(f'[{i}] done {have//2**20} MB', flush=True)
            return
        try:
            req = urllib.request.Request(FINAL_URL, headers={'Range': f'bytes={s + have}-{e}', 'User-Agent': 'curl/8.9'})
            with urllib.request.urlopen(req, timeout=90) as r, open(part, 'ab') as f:
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    f.write(b)
                    if time.time() - last > 30:
                        last = time.time()
                        print(f'[{i}] {f.tell()//2**20}/{want//2**20} MB', flush=True)
        except Exception as ex:
            print(f'[{i}] retry: {ex}', flush=True)
            time.sleep(3)

path = os.path.join(DIR, NAME)
if os.path.exists(path) and os.path.getsize(path) == TARGET:
    print('ALREADY-DONE')
    raise SystemExit
print('resolving url', flush=True)
FINAL_URL = resolve()
print('final url host:', FINAL_URL.split('/')[2], flush=True)

th = []
chunk = -(-TARGET // N)
for i in range(N):
    s = i * chunk
    e = min((i + 1) * chunk, TARGET) - 1
    if s > e:
        break
    t = threading.Thread(target=fetch, args=(i, s, e))
    t.start()
    th.append(t)
for t in th:
    t.join()

with open(path, 'wb') as out:
    for i in range(N):
        p = os.path.join(DIR, f'part{i}.bin')
        with open(p, 'rb') as f:
            while True:
                b = f.read(1 << 22)
                if not b:
                    break
                out.write(b)
sz = os.path.getsize(path)
print('final size', sz, flush=True)
if sz == TARGET:
    for i in range(N):
        p = os.path.join(DIR, f'part{i}.bin')
        if os.path.exists(p):
            os.remove(p)
    print('MERGED-OK', flush=True)
else:
    print('SIZE-MISMATCH', flush=True)