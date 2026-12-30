"""Speech-to-text on this machine with TinyASR (https://github.com/dkaraush/tinyasr, Apache-2.0): free, no upload.

Needs its library and one language pack in ~/.class-attendance-agent/tinyasr (or $CAA_TINYASR_DIR); `caa asr install` puts
them there. Without them the deciding model listens by itself (dearer), and `caa doctor` fails with the fix."""
import ctypes as C, gzip, json, os, shutil, subprocess, sys, threading

COMMIT = 'c2e03f2'                 # the source the C calls below were written for
REPO = 'https://github.com/dkaraush/tinyasr.git'
PACKS = {'fa': 'fa', 'en': 'en-ru-uk', 'ar': 'ar', 'tr': 'tr-az', 'fr': 'fr-de', 'de': 'fr-de'}
THREADS = 2


class Unavailable(RuntimeError):
    """Not installed here, or no pack for the language."""


def home():
    return os.environ.get('CAA_TINYASR_DIR') or os.path.expanduser('~/.class-attendance-agent/tinyasr')


def lib_name():
    return {'darwin': 'libtinyasr.dylib', 'win32': 'tinyasr.dll'}.get(sys.platform, 'libtinyasr.so')


def missing(code):
    """The files still needed for a language code ([] = ready)."""
    if code not in PACKS:
        return ['a language pack for %r' % (code or 'this language')]
    return [f for f in (lib_name(), PACKS[code] + '.tzf', 'silero_vad.onnx') if not os.path.exists(os.path.join(home(), f))]


class Engine:
    def __init__(self, code):
        gone = missing(code)
        if gone:
            raise Unavailable('TinyASR is not installed (missing %s): caa asr install' % ', '.join(gone))
        L = self.lib = C.CDLL(os.path.join(home(), lib_name()))
        P, S = C.c_void_p, C.c_char_p
        for name, res, args in (('load_file', P, [S, S, S, C.c_size_t]), ('set_threads', None, [P, C.c_uint32]),
                                ('file_new', P, [P, S, C.c_uint32, S, C.c_size_t]), ('file_push', None, [P, P, C.c_size_t]),
                                ('file_finish', None, [P]), ('file_next', S, [P]), ('file_free', None, [P])):
            f = getattr(L, 'tinyasr_' + name)
            f.restype, f.argtypes = res, args
        err = C.create_string_buffer(512)
        self.code, self.lock = code.encode(), threading.Lock()
        self.models = L.tinyasr_load_file(os.path.join(home(), PACKS[code] + '.tzf').encode(),
                                          os.path.join(home(), 'silero_vad.onnx').encode(), err, 512)
        if not self.models:
            raise Unavailable('TinyASR could not load its files: %s' % err.value.decode('utf-8', 'replace'))
        L.tinyasr_set_threads(self.models, THREADS)

    def words(self, pcm):
        """[{text, start, end}] of 16 kHz mono 16-bit sound (array('h'))."""
        n = len(pcm)
        buf = (C.c_float * n)(*[x / 32768.0 for x in pcm])
        with self.lock:
            err = C.create_string_buffer(512)
            f = self.lib.tinyasr_file_new(self.models, self.code, 0, err, 512)
            if not f:
                raise RuntimeError('TinyASR: %s' % err.value.decode('utf-8', 'replace'))
            try:
                self.lib.tinyasr_file_push(f, buf, n)
                self.lib.tinyasr_file_finish(f)
                out = []
                while True:
                    r = self.lib.tinyasr_file_next(f)
                    if not r:
                        return out
                    out += json.loads(r)
            finally:
                self.lib.tinyasr_file_free(f)


_engines, _guard = {}, threading.Lock()


def engine(code):
    with _guard:
        if code not in _engines:
            _engines[code] = Engine(code)
        return _engines[code]


def transcribe(pcm, code, lead_s=0.0):
    """What is said after the first `lead_s` seconds; the lead only helps the model with the first words."""
    ws = engine(code).words(pcm)
    return ' '.join(w['text'] for w in ws if (w['start'] + w['end']) / 2 >= lead_s).strip()


def install(code, say=print):
    """Build the library with cargo and unpack the language pack that comes with the source."""
    if code not in PACKS:
        raise Unavailable('TinyASR is not set up for this language in caa; the fallback model is used')
    if not missing(code):
        return 'already installed in %s' % home()
    for tool, how in (('git', 'install git'), ('cargo', 'install Rust from https://rustup.rs')):
        if not shutil.which(tool):
            raise Unavailable('%s is needed to build TinyASR: %s, then run this again' % (tool, how))
    os.makedirs(home(), exist_ok=True)
    src = os.path.join(home(), 'source')
    if not os.path.isdir(src):
        say('downloading TinyASR (about 40 MB)')
        subprocess.run(['git', 'clone', '-q', '--filter=blob:none', '--no-checkout', REPO, src], check=True)
    want = ['/Cargo.toml', '/src/', '/include/', '/models/%s.tzf.gz' % PACKS[code], '/models/silero_vad.onnx.gz']
    subprocess.run(['git', '-C', src, 'sparse-checkout', 'set', '--no-cone'] + want, check=True)
    subprocess.run(['git', '-C', src, 'checkout', '-q', COMMIT], check=True)
    say('building')
    subprocess.run(['cargo', 'rustc', '-q', '--release', '--features', 'c-api', '--crate-type', 'cdylib'], cwd=src, check=True)
    shutil.copy(os.path.join(src, 'target', 'release', lib_name()), home())
    for f in (PACKS[code] + '.tzf', 'silero_vad.onnx'):
        with gzip.open(os.path.join(src, 'models', f + '.gz')) as a, open(os.path.join(home(), f), 'wb') as b:
            shutil.copyfileobj(a, b)
    shutil.rmtree(src, ignore_errors=True)
    engine(code)
    return 'installed in %s' % home()
