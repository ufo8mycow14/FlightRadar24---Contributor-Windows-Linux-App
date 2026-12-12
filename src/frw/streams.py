"""Bounded AVR, Beast and SBS streams. Beast clocks are never fabricated."""
from dataclasses import dataclass
import queue,re,select,socket,threading
from pyModeS._altcode import altcode_to_altitude

MLAT_RESULT_TIMESTAMP = bytes.fromhex('FF004D4C4154')
MLAT_RESULT_TIMESTAMP_TICKS = int.from_bytes(MLAT_RESULT_TIMESTAMP, 'big')

def legacy_interpretations(payload: bytes) -> dict[str, str | int | bool]:
    word = int.from_bytes(payload, 'big')
    if len(payload) != 2 or word & 0x8808:
        return {}
    result: dict[str, str | int | bool] = {'possible_mode_a':f'{word & 0x7777:04X}', 'spi':bool(word & 0x80)}
    if not word & 0x81:
        pulse_order = (4,12,5,13,6,14,None,8,None,9,1,10,2)
        field = sum(((word >> bit) & 1) << (12-index) for index,bit in enumerate(pulse_order) if bit is not None)
        altitude = altcode_to_altitude(field)
        if altitude is not None:
            result['possible_mode_c_ft'] = altitude
    return result

@dataclass(frozen=True)
class Frame:
    data: bytes
    timestamp: int|None = None
    signal: int|None = None
    corrected: int|None = None
    def avr(self) -> bytes:
        prefix='*' if self.timestamp is None else f'@{self.timestamp:012X}'
        return (prefix+self.data.hex().upper()+';\r\n').encode('ascii')
    def beast(self) -> bytes | None:
        if self.timestamp is None or len(self.data) not in (2,7,14):return None
        code={2:0x31,7:0x32,14:0x33}[len(self.data)]
        body=self.timestamp.to_bytes(6,'big')+bytes([self.signal or 0])+self.data
        return b'\x1a'+bytes([code])+body.replace(b'\x1a',b'\x1a\x1a')

class AVRParser:
    def __init__(self) -> None:
        self.buffer = bytearray()

    def feed(self, data: bytes) -> list[Frame]:
        self.buffer.extend(data);result=[]
        while b';' in self.buffer:
            i=self.buffer.index(ord(';'));part=bytes(self.buffer[:i+1]);del self.buffer[:i+1]
            m=re.search(rb'(?:~([A-Fa-f0-9]{2})([012]))?([*@])([A-Fa-f0-9]+);$',part)
            if not m:continue
            value=m[4];timestamp=None
            if m[3]==b'@':
                if len(value) not in (16,26,40):continue
                timestamp=int(value[:12],16);value=value[12:]
                if timestamp == MLAT_RESULT_TIMESTAMP_TICKS:continue
            if len(value) in (4,14,28):result.append(Frame(bytes.fromhex(value.decode()),timestamp,
                int(m[1],16) if m[1] else None,int(m[2]) if m[2] else None))
        if len(self.buffer)>8192:self.buffer.clear()
        return result

class BeastParser:
    LENGTHS={0x31:9,0x32:14,0x33:21}
    # mlat-client encodes calculated positions as ordinary DF18 frames with
    # this non-receiver timestamp sentinel. They are derived results, not RF
    # arrivals, so they must not enter the local receiver/feed path.
    MLAT_RESULT_TIMESTAMP = MLAT_RESULT_TIMESTAMP
    def __init__(self) -> None:
        self.buffer = bytearray()

    def feed(self, data: bytes) -> list[Frame]:
        self.buffer.extend(data);frames=[]
        while len(self.buffer)>=2:
            if self.buffer[0]!=0x1a or self.buffer[1] not in self.LENGTHS:del self.buffer[0];continue
            count=self.LENGTHS[self.buffer[1]];body=bytearray();i=2;incomplete=False;malformed=False
            while len(body)<count:
                if i>=len(self.buffer):incomplete=True;break
                b=self.buffer[i];i+=1
                if b==0x1a:
                    if i>=len(self.buffer):incomplete=True;break
                    if self.buffer[i]!=0x1a:malformed=True;break
                    i+=1
                body.append(b)
            if incomplete:break
            if malformed:del self.buffer[:max(1,i-1)];continue
            del self.buffer[:i]
            if bytes(body[:6]) == self.MLAT_RESULT_TIMESTAMP:
                continue
            frames.append(Frame(bytes(body[7:]),int.from_bytes(body[:6],'big'),body[6]))
        if len(self.buffer)>65536:self.buffer.clear()
        return frames

class Broadcast:
    def __init__(self, host: str, port: int, *, monitor_disconnects: bool = False) -> None:
        self.monitor_disconnects = monitor_disconnects
        self.socket=socket.socket()
        try:
            self.socket.setsockopt(socket.SOL_SOCKET,getattr(socket,'SO_EXCLUSIVEADDRUSE',socket.SO_REUSEADDR),1)
            self.socket.bind((host,port));self.socket.listen(16);self.socket.settimeout(.5)
        except OSError:
            self.socket.close()
            raise
        self.port = self.socket.getsockname()[1]
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.clients: dict[socket.socket, queue.Queue[bytes]] = {}
        threading.Thread(target=self._accept,daemon=True).start()
    def _accept(self) -> None:
        while not self.stop.is_set():
            try:client,_=self.socket.accept()
            except socket.timeout:continue
            except OSError:break
            client.settimeout(2)
            outgoing: queue.Queue[bytes] = queue.Queue(256)
            with self.lock:
                if self.stop.is_set() or len(self.clients) >= 32:
                    client.close()
                    continue
                self.clients[client]=outgoing
            threading.Thread(target=self._send,args=(client,outgoing),daemon=True).start()
    def _send(self, client: socket.socket, q: queue.Queue[bytes]) -> None:
        try:
            while not self.stop.is_set():
                try:data=q.get(timeout=.5)
                except queue.Empty:
                    if self.monitor_disconnects:
                        # Drain optional Beast client commands. Only this worker
                        # reads the socket, including the EOF after those bytes.
                        readable, _, _ = select.select([client], [], [], 0)
                        if readable and not client.recv(4096):
                            break
                    continue
                client.sendall(data)
        except OSError:pass
        finally:
            with self.lock:self.clients.pop(client,None)
            client.close()
    def publish(self, data: bytes | None) -> None:
        if not data:return
        with self.lock:
            for client,q in list(self.clients.items()):
                try:q.put_nowait(data)
                except queue.Full:
                    try:client.shutdown(socket.SHUT_RDWR)
                    except OSError:pass
                    self.clients.pop(client,None)
    @property
    def client_count(self) -> int:
        with self.lock:
            return len(self.clients)
    def close(self) -> None:
        self.stop.set();self.socket.close()
        with self.lock:
            for client in self.clients:
                try:client.shutdown(socket.SHUT_RDWR)
                except OSError:pass
            self.clients.clear()
