import importlib.util
import json
import os
import subprocess
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("expose-content-io-asyncify.py")
spec = importlib.util.spec_from_file_location("expose_content_io_asyncify", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


SAMPLE_JS = (
    b"var Asyncify={State:{Normal:0,Unwinding:1,Rewinding:2},state:0,StackSize:65536,};"
    b'if(typeof MainLoop!="undefined"&&MainLoop.func){MainLoop.resume()}'
    b"var doReadv=(stream,iov,iovcnt,offset)=>{var ret=0;for(var i=0;i<iovcnt;i++){"
    b"var ptr=HEAPU32[iov>>2];var len=HEAPU32[iov+4>>2];iov+=8;"
    b"var curr=FS.read(stream,HEAP8,ptr,len,offset);if(curr<0)return-1;ret+=curr;"
    b'if(curr<len)break;if(typeof offset!="undefined"){offset+=curr}}return ret};'
)


class ExposeAsyncifyTests(unittest.TestCase):
    def test_patches_markers_and_rejects_double_patch(self):
        patched = module.patch_payload(SAMPLE_JS)
        self.assertIn(b'Module["retromContentIOAsyncify"]=()=>Asyncify;var Asyncify={', patched)
        self.assertIn(b"!Module.retromContentIOStartupPending){MainLoop.resume()}", patched)
        self.assertIn(b"Asyncify.retromReadv", patched)
        with self.assertRaisesRegex(ValueError, "EMULATORJS_RUNTIME_ASYNCIFY_INVALID"):
            module.patch_payload(patched)

    def test_rejects_default_8192_stack_size(self):
        wrong_stack = SAMPLE_JS.replace(b"StackSize:65536,", b"StackSize:8192,")
        with self.assertRaisesRegex(ValueError, "EMULATORJS_RUNTIME_ASYNCIFY_STACK_INVALID"):
            module.patch_payload(wrong_stack)

    def test_do_readv_preserves_position_and_multi_iovec_across_unwind_rewind(self):
        patched = module.patch_payload(SAMPLE_JS).decode("utf-8")
        # Run the exact patched doReadv snippet in Node to verify both:
        # 1) stale handleSleep return value during unwind never corrupts stream.position
        # 2) i=0 sync hit + i=1 async miss resumes cleanly at i=1 with preserved ret
        harness = f"""
const Module = {{}};
const MainLoop = {{ func: () => {{}}, resumed: 0, resume() {{ this.resumed++; }} }};
const mem = new ArrayBuffer(1024);
const HEAP8 = new Int8Array(mem);
const HEAPU32 = new Uint32Array(mem);
const backing = new Uint8Array(64);
for (let i = 0; i < backing.length; i++) backing[i] = i + 1;
let staleReturn = 99;
let pendingWake = null;
const FS = {{
  read(stream, buffer, offset, length, position) {{
    const seeking = typeof position !== "undefined";
    if (!seeking) position = stream.position;
    const bytesRead = stream.stream_ops.read(stream, buffer, offset, length, position);
    if (!seeking) stream.position += bytesRead;
    return bytesRead;
  }},
}};
{patched}
// Populate 2 iovecs at byte 0: iov[0] = (ptr=128, len=10), iov[1] = (ptr=256, len=6)
HEAPU32[0] = 128; HEAPU32[1] = 10;
HEAPU32[2] = 256; HEAPU32[3] = 6;

// Case A: i=0 sync hit (10 bytes), i=1 async miss (6 bytes) with stale return=99
let missOnce = true;
const stream = {{
  position: 4,
  stream_ops: {{
    read(_s, buf, off, len, pos) {{
      if (Asyncify.state === Asyncify.State.Rewinding) {{
        Asyncify.state = Asyncify.State.Normal;
        return pendingWake;
      }}
      if (pos === 14 && missOnce) {{
        missOnce = false;
        buf.set(backing.subarray(pos, pos + len), off);
        pendingWake = len;
        Asyncify.state = Asyncify.State.Unwinding;
        return staleReturn; // simulate stale Asyncify.handleSleepReturnValue!
      }}
      buf.set(backing.subarray(pos, pos + len), off);
      return len;
    }},
  }},
}};

const unwindRet = doReadv(stream, 0, 2);
if (unwindRet !== 10) throw new Error("unexpected unwindRet " + unwindRet);
if (stream.position !== 14) throw new Error("stream.position corrupted on unwind: " + stream.position);
Asyncify.state = Asyncify.State.Rewinding;
const finalRet = doReadv(stream, 0, 2);
if (finalRet !== 16) throw new Error("unexpected finalRet " + finalRet);
if (stream.position !== 20) throw new Error("unexpected final position " + stream.position);
const got0 = Array.from(new Uint8Array(mem, 128, 10));
const got1 = Array.from(new Uint8Array(mem, 256, 6));
const exp0 = Array.from(backing.subarray(4, 14));
const exp1 = Array.from(backing.subarray(14, 20));
if (JSON.stringify(got0) !== JSON.stringify(exp0)) throw new Error("iov0 mismatch");
if (JSON.stringify(got1) !== JSON.stringify(exp1)) throw new Error("iov1 mismatch");

// Case B: i=0 suspends, then i=1 also suspends
let suspend0 = true, suspend1 = true;
const stream2 = {{
  position: 20,
  stream_ops: {{
    read(_s, buf, off, len, pos) {{
      if (Asyncify.state === Asyncify.State.Rewinding) {{
        Asyncify.state = Asyncify.State.Normal;
        return pendingWake;
      }}
      if (pos === 20 && suspend0) {{
        suspend0 = false;
        buf.set(backing.subarray(pos, pos + len), off);
        pendingWake = len;
        Asyncify.state = Asyncify.State.Unwinding;
        return 77;
      }}
      if (pos === 30 && suspend1) {{
        suspend1 = false;
        buf.set(backing.subarray(pos, pos + len), off);
        pendingWake = len;
        Asyncify.state = Asyncify.State.Unwinding;
        return 88;
      }}
      buf.set(backing.subarray(pos, pos + len), off);
      return len;
    }},
  }},
}};
doReadv(stream2, 0, 2);
if (stream2.position !== 20) throw new Error("caseB pos after i0 unwind: " + stream2.position);
Asyncify.state = Asyncify.State.Rewinding;
doReadv(stream2, 0, 2);
if (stream2.position !== 30) throw new Error("caseB pos after i1 unwind: " + stream2.position);
Asyncify.state = Asyncify.State.Rewinding;
const finalRet2 = doReadv(stream2, 0, 2);
if (finalRet2 !== 16 || stream2.position !== 36) throw new Error("caseB final mismatch: " + finalRet2 + "," + stream2.position);
console.log(JSON.stringify({{ok: true, resumed: MainLoop.resumed, exposed: Module.retromContentIOAsyncify() === Asyncify}}));
"""
        node = os.environ.get("RETROM_NODE", "node")
        result = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=True)
        parsed = json.loads(result.stdout)
        self.assertTrue(parsed["ok"])
        self.assertTrue(parsed["exposed"])
        self.assertEqual(parsed["resumed"], 1)


if __name__ == "__main__":
    unittest.main()
