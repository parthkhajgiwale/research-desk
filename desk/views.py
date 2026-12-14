import json

from django.http import StreamingHttpResponse, JsonResponse
from django.shortcuts import render

from . import engine

STATES = {}   # session id -> {"last": result}  (in memory; lost on restart)


def index(request):
    return render(request, "desk/index.html", {"model": engine.MODEL_ID, "max_sources": engine.MAX_SOURCES})


def ask_stream(request):
    question = request.GET.get("q", "").strip()[:600]
    mode = request.GET.get("mode", "research")
    sid = request.GET.get("sid", "default")[:64]
    state = STATES.setdefault(sid, {"last": None})

    def gen():
        try:
            for event in engine.stream(question, state, mode):
                yield f"data: {json.dumps(event, default=str)}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'type': 'error', 'message': f'{type(e).__name__}: {e}'})}\n\n"
        yield 'data: {"type": "done"}\n\n'

    resp = StreamingHttpResponse(gen(), content_type="text/event-stream")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp


def reset(request):
    STATES.pop(request.GET.get("sid", ""), None)
    return JsonResponse({"ok": True})
