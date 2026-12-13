#!/usr/bin/env python3
"""Expose the pinned EmulatorJS Asyncify runtime to its shared virtual FS mount."""

import sys
from pathlib import Path

REQUIRED_STACK_SIZE = b"StackSize:65536,"
ASYNCIFY_MARKER = b"var Asyncify={"
RESUME_MARKER = b'if(typeof MainLoop!="undefined"&&MainLoop.func){MainLoop.resume()}'
READV_MARKER = (
    b"var doReadv=(stream,iov,iovcnt,offset)=>{var ret=0;for(var i=0;i<iovcnt;i++){"
    b"var ptr=HEAPU32[iov>>2];var len=HEAPU32[iov+4>>2];iov+=8;"
    b"var curr=FS.read(stream,HEAP8,ptr,len,offset);if(curr<0)return-1;ret+=curr;"
    b'if(curr<len)break;if(typeof offset!="undefined"){offset+=curr}}return ret};'
)
READV_REPLACEMENT = (
    b"var doReadv=(stream,iov,iovcnt,offset)=>{var ret=0,i=0;"
    b"if(Asyncify.state===Asyncify.State.Rewinding&&Asyncify.retromReadv){"
    b"var saved=Asyncify.retromReadv;Asyncify.retromReadv=null;"
    b"i=saved.i;ret=saved.ret;offset=saved.offset;iov+=i*8}"
    b"else{Asyncify.retromReadv=null}"
    b"for(;i<iovcnt;i++){"
    b"var ptr=HEAPU32[iov>>2];var len=HEAPU32[iov+4>>2];iov+=8;"
    b"var pos=stream.position;"
    b"var curr=FS.read(stream,HEAP8,ptr,len,offset);"
    b"if(Asyncify.state===Asyncify.State.Unwinding){"
    b"stream.position=pos;Asyncify.retromReadv={i,ret,offset};return ret}"
    b"if(curr<0){stream.position=pos;return-1}"
    b"ret+=curr;if(curr<len)break;"
    b'if(typeof offset!="undefined"){offset+=curr}}return ret};'
)


def patch_payload(payload: bytes) -> bytes:
    if payload.count(ASYNCIFY_MARKER) != 1 or b"retromContentIOAsyncify" in payload:
        raise ValueError("EMULATORJS_RUNTIME_ASYNCIFY_INVALID")
    if payload.count(REQUIRED_STACK_SIZE) != 1:
        raise ValueError("EMULATORJS_RUNTIME_ASYNCIFY_STACK_INVALID")
    payload = payload.replace(
        ASYNCIFY_MARKER,
        b'Module["retromContentIOAsyncify"]=()=>Asyncify;var Asyncify={',
    )
    # callMain can suspend before the game loop is ready; EmulatorJS resumes it
    # after Asyncify finishes the startup rewind.
    if payload.count(RESUME_MARKER) != 1:
        raise ValueError("EMULATORJS_RUNTIME_ASYNCIFY_INVALID")
    payload = payload.replace(
        RESUME_MARKER,
        b'if(typeof MainLoop!="undefined"&&MainLoop.func&&!Module.retromContentIOStartupPending){MainLoop.resume()}',
    )
    # A single WASI fd_read may include several iovecs (musl stdio uses iovcnt=2).
    # While unwinding, handleSleep returns the stale previous return value, which
    # causes FS.read to advance stream.position prematurely; restore stream.position
    # and resume the remaining iovecs at the suspended index/accumulator on rewind.
    if payload.count(READV_MARKER) != 1:
        raise ValueError("EMULATORJS_RUNTIME_ASYNCIFY_INVALID")
    payload = payload.replace(READV_MARKER, READV_REPLACEMENT)
    return payload


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("EMULATORJS_RUNTIME_ASYNCIFY_INVALID")
    path = Path(sys.argv[1])
    try:
        patched = patch_payload(path.read_bytes())
    except ValueError as error:
        raise SystemExit(str(error)) from error
    path.write_bytes(patched)


if __name__ == "__main__":
    main()
