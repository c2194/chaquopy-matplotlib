from flask import Flask, jsonify, request, Response, send_file
import os
import sys
import json
import threading
import traceback
import base64
import time
import queue
from urllib.parse import quote
from PIL import Image
import io
import socket
from werkzeug.serving import ThreadedWSGIServer, WSGIRequestHandler

_app = Flask(__name__)
_started = False
_lock = threading.Lock()

# ── SSE 实时推送 ──────────────────────────────────────────────────────────────
_sse_clients = []          # list of queue.Queue, 每个连接一个
_sse_lock = threading.Lock()

def _sse_broadcast(data: dict):
    """向所有 SSE 连接广播一条消息。"""
    msg = "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"
    with _sse_lock:
        for q in list(_sse_clients):
            try:
                q.put_nowait(msg)
            except Exception:
                pass

@_app.route("/api/events")
def sse_events():
    """Server-Sent Events 端点，供前端实时接收推送。"""
    q = queue.Queue()
    with _sse_lock:
        _sse_clients.append(q)
    def _generate():
        try:
            yield "data: {\"type\":\"connected\"}\n\n"
            while True:
                try:
                    msg = q.get(timeout=25)
                    yield msg
                except queue.Empty:
                    yield "data: {\"type\":\"ping\"}\n\n"  # keepalive
        finally:
            with _sse_lock:
                try:
                    _sse_clients.remove(q)
                except ValueError:
                    pass
    return Response(
        _generate(),
        content_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )
# ─────────────────────────────────────────────────────────────────────────────
_server_threads = []
_server_instances = []
SERVER_PORT = 8090

MEDIA_ROOT = "/storage/emulated/0"
MEDIA_DIRS = ["DCIM", "Pictures", "Movies", "Music", "Download"]

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp"}
THUMB_SIZE = (160, 160)

# 读取 setup.json 配置
_SETUP_JSON_PATH = os.path.join(os.path.dirname(__file__), "setup.json")
def _load_setup():
    try:
        with open(_SETUP_JSON_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def _gallery_password():
    setup = _load_setup()
    return str(setup.get("gallery", {}).get("password", "1234"))

# ---------------------------------------------------------------------------
#  /dev  — 动态 Python 执行端点 (开发热加载)
# ---------------------------------------------------------------------------
_SCRIPTS_DIR = None
_DEV_HTML_PATH = os.path.join(os.path.dirname(__file__), "dev_console.html")


def _get_scripts_dir():
    """Return (and create) a writable directory for uploaded Python scripts."""
    global _SCRIPTS_DIR
    if _SCRIPTS_DIR is None:
        home = os.environ.get("HOME", "/data/local/tmp")
        _SCRIPTS_DIR = os.path.join(home, "py_scripts")
        os.makedirs(_SCRIPTS_DIR, exist_ok=True)
    return _SCRIPTS_DIR


def _missing_dev_html_response(exc):
    return Response(
        "<!doctype html><html><head><meta charset=\"utf-8\">"
        "<title>Missing dev console</title>"
        "<style>body{font-family:sans-serif;margin:24px;line-height:1.6}"
        "code{background:#f4f4f4;padding:2px 4px;border-radius:4px}</style>"
        "</head><body>"
        "<h2>dev_console.html not found</h2>"
        f"<p>Expected file: <code>{_DEV_HTML_PATH}</code></p>"
        f"<p>Error: <code>{exc}</code></p>"
        "</body></html>",
        status=500,
        mimetype="text/html",
    )


def _exec_python(code, filename=None):
    """Execute *code* and capture stdout, stderr, matplotlib images, and errors."""
    old_stdout, old_stderr = sys.stdout, sys.stderr
    captured_out = io.StringIO()
    captured_err = io.StringIO()
    sys.stdout = captured_out
    sys.stderr = captured_err

    images = []
    error = None
    t0 = time.time()

    try:
        # Clear any leftover matplotlib figures
        try:
            import matplotlib
            matplotlib.use("Agg")          # non-interactive backend
            import matplotlib.pyplot as plt
            plt.close("all")
        except ImportError:
            pass

        exec_globals = {"__name__": "__main__", "__file__": filename or "<dev>"}
        exec(compile(code, filename or "<dev>", "exec"), exec_globals)

        # Capture any figures that were created
        try:
            import matplotlib.pyplot as plt
            for fig_num in plt.get_fignums():
                fig = plt.figure(fig_num)
                buf = io.BytesIO()
                fig.savefig(buf, format="png", bbox_inches="tight")
                buf.seek(0)
                images.append(base64.b64encode(buf.getvalue()).decode("ascii"))
            plt.close("all")
        except ImportError:
            pass
    except Exception:
        error = traceback.format_exc()
    finally:
        sys.stdout = old_stdout
        sys.stderr = old_stderr

    elapsed = round(time.time() - t0, 3)
    return {
        "ok": error is None,
        "stdout": captured_out.getvalue(),
        "stderr": captured_err.getvalue(),
        "error": error,
        "images": images,          # base64‑encoded PNG list
        "elapsed_s": elapsed,
    }


# ---- REST endpoints ------------------------------------------------------

@_app.route("/dev")
def dev_page():
    try:
        return send_file(_DEV_HTML_PATH, mimetype="text/html", conditional=True, max_age=0)
    except OSError as exc:
        return _missing_dev_html_response(exc)


@_app.route("/api/dev/exec", methods=["POST"])
@_app.route("/dev/exec", methods=["POST"])
def dev_exec():
    """Execute Python code sent via form / JSON / raw body / file upload."""
    code = None
    filename = None

    ct = request.content_type or ""
    if "multipart/form-data" in ct:
        f = request.files.get("file")
        if f and f.filename:
            code = f.read().decode("utf-8", errors="replace")
            filename = f.filename
        else:
            code = request.form.get("code", "")
    elif request.is_json:
        data = request.get_json(silent=True) or {}
        code = data.get("code", "")
        filename = data.get("filename")
    else:
        code = request.data.decode("utf-8", errors="replace")

    if not code or not code.strip():
        return jsonify(ok=False, error="No code provided"), 400

    # Optionally save to scripts dir
    if filename:
        safe_name = os.path.basename(filename)
        if safe_name.endswith(".py"):
            dest = os.path.join(_get_scripts_dir(), safe_name)
            with open(dest, "w", encoding="utf-8") as fp:
                fp.write(code)

    result = _exec_python(code, filename)
    return jsonify(result)


@_app.route("/api/dev/upload", methods=["POST"])
@_app.route("/dev/upload", methods=["POST"])
def dev_upload():
    """Save an uploaded .py file without executing it."""
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify(ok=False, error="No file"), 400
    safe_name = os.path.basename(f.filename)
    dest = os.path.join(_get_scripts_dir(), safe_name)
    f.save(dest)
    return jsonify(ok=True, saved=safe_name)


@_app.route("/api/dev/files")
@_app.route("/dev/files")
def dev_files():
    """List saved Python scripts."""
    scripts_dir = _get_scripts_dir()
    try:
        files = sorted(f for f in os.listdir(scripts_dir) if f.endswith(".py"))
    except OSError:
        files = []
    return jsonify(ok=True, files=files, dir=scripts_dir)


@_app.route("/api/dev/files/<name>")
@_app.route("/dev/files/<name>")
def dev_file_read(name):
    """Read a saved script."""
    safe = os.path.basename(name)
    path = os.path.join(_get_scripts_dir(), safe)
    if not os.path.isfile(path):
        return jsonify(ok=False, error="not found"), 404
    with open(path, "r", encoding="utf-8", errors="replace") as fp:
        content = fp.read()
    return jsonify(ok=True, name=safe, content=content)


@_app.route("/api/dev/files/<name>", methods=["DELETE"])
@_app.route("/dev/files/<name>", methods=["DELETE"])
def dev_file_delete(name):
    """Delete a saved script."""
    safe = os.path.basename(name)
    path = os.path.join(_get_scripts_dir(), safe)
    if os.path.isfile(path):
        os.remove(path)
    return jsonify(ok=True, deleted=safe)


@_app.route("/api/dev/run/<name>", methods=["POST"])
@_app.route("/dev/run/<name>", methods=["POST"])
def dev_run_saved(name):
    """Execute a previously uploaded script by name."""
    safe = os.path.basename(name)
    path = os.path.join(_get_scripts_dir(), safe)
    if not os.path.isfile(path):
        return jsonify(ok=False, error=f"{safe} not found"), 404
    with open(path, "r", encoding="utf-8", errors="replace") as fp:
        code = fp.read()
    result = _exec_python(code, safe)
    return jsonify(result)

_INDEX_HTML_PATH   = os.path.join(os.path.dirname(__file__), "index.html")
_GALLERY_HTML_PATH = os.path.join(os.path.dirname(__file__), "gallery.html")

# 相册扫描目录（按优先级顺序）
GALLERY_SCAN_DIRS = ["DCIM", "Pictures"]


def _iter_images():
    """Yield image file paths in os.walk order (fast, no full scan needed)."""
    for folder in GALLERY_SCAN_DIRS:
        base = os.path.join(MEDIA_ROOT, folder)
        if not os.path.isdir(base):
            continue
        try:
            for root, dirs, files in os.walk(base):
                dirs.sort()
                # 目录内按 mtime 倒序，保证同一目录里新图先出
                file_mtimes = []
                for name in files:
                    if _is_image(name) and not name.startswith(".trashed-"):
                        full = os.path.join(root, name)
                        try:
                            mtime = os.path.getmtime(full)
                        except OSError:
                            mtime = 0
                        file_mtimes.append((mtime, full))
                file_mtimes.sort(reverse=True)
                for _, full in file_mtimes:
                    yield full
        except OSError:
            pass


def _scan_images(limit=30, offset=0):
    """Early-exit scan: stop walking as soon as we have offset+limit images."""
    need   = offset + limit
    found  = []          # 只收集到 need 条就停
    has_more = False

    for path in _iter_images():
        found.append(path)
        if len(found) > need:   # 多取 1 条，用来判断 has_more
            has_more = True
            break

    page = found[offset:offset + limit]
    return {
        "ok": True,
        "has_more": has_more,
        "offset": offset,
        "images": [{"path": p} for p in page],
    }


@_app.route("/gallery")
def gallery_page():
    try:
        return send_file(_GALLERY_HTML_PATH, mimetype="text/html", conditional=True, max_age=0)
    except OSError as exc:
        return (f"gallery.html not found: {exc}", 500)


@_app.route("/api/gallery")
def api_gallery():
    try:
        limit  = max(1, min(int(request.args.get("limit",  "60")),  200))
        offset = max(0,     int(request.args.get("offset", "0")))
    except (TypeError, ValueError):
        limit, offset = 60, 0
    return jsonify(_scan_images(limit, offset))


@_app.route("/")
def index():
    try:
        return send_file(_INDEX_HTML_PATH, mimetype="text/html", conditional=True, max_age=0)
    except OSError:
        return "ok"


@_app.route("/health")
def health():
    return jsonify(status="ok")


def _safe_list_dir(path, max_entries=None, offset=0):
    try:
        entries = []
        with os.scandir(path) as it:
            for entry in it:
                info = {
                    "name": entry.name,
                    "is_dir": entry.is_dir(follow_symlinks=False),
                }
                try:
                    stat = entry.stat(follow_symlinks=False)
                    info["mtime"] = int(stat.st_mtime)
                except OSError:
                    info["mtime"] = None
                if entry.is_file(follow_symlinks=False):
                    try:
                        info["size"] = entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        info["size"] = None
                entries.append(info)

        # Keep output stable and easier to browse: directories first, then files.
        # Newest files first (closest to current time at top), then directories.
        entries.sort(
            key=lambda x: (
                1 if x.get("is_dir", False) else 0,
                -(x.get("mtime") or -1),
                x.get("name", "").lower(),
            )
        )

        total = len(entries)
        safe_offset = max(0, int(offset or 0))
        if max_entries is None:
            page_entries = entries[safe_offset:]
        else:
            safe_limit = max(1, int(max_entries))
            page_entries = entries[safe_offset:safe_offset + safe_limit]

        next_offset = safe_offset + len(page_entries)
        has_more = next_offset < total
        return {
            "ok": True,
            "path": path,
            "entries": page_entries,
            "offset": safe_offset,
            "returned": len(page_entries),
            "total": total,
            "has_more": has_more,
            "next_offset": next_offset if has_more else None,
        }
    except OSError as exc:
        return {"ok": False, "path": path, "error": str(exc)}


def _normalize_media_path(subpath):
    if not subpath:
        return MEDIA_ROOT
    if subpath.startswith("/"):
        full_path = os.path.realpath(subpath)
    else:
        full_path = os.path.realpath(os.path.join(MEDIA_ROOT, subpath))
    if not full_path.startswith(os.path.realpath(MEDIA_ROOT) + os.sep) and full_path != os.path.realpath(MEDIA_ROOT):
        return None
    return full_path


def _is_image(name):
    return os.path.splitext(name.lower())[1] in IMAGE_EXTS


def _render_dir_page(title, path, entries, error=None, paging=None):
    rows = []
    if path and path != MEDIA_ROOT:
        parent = os.path.dirname(path)
        rows.append(f"<li><a href=\"/file?path={quote(parent)}\">..</a></li>")
    if error:
        rows.append(f"<li><strong>Error:</strong> {error}</li>")

    for entry in entries:
        name = entry.get("name", "")
        is_dir = entry.get("is_dir")
        size = entry.get("size")
        mtime = entry.get("mtime")
        label = name + ("/" if is_dir else "")
        target_path = os.path.join(path, name) if path else name
        is_image = (not is_dir) and _is_image(name)
        href = f"/file?path={quote(target_path)}" if is_dir else (
            f"/preview?path={quote(target_path)}" if is_image else f"/download?path={quote(target_path)}"
        )
        size_text = f" {size} bytes" if size is not None and not is_dir else ""
        time_text = f" mtime={mtime}" if mtime is not None else ""
        type_text = "dir" if is_dir else "file"
        link = f"<a href=\"{href}\">{label}</a>"
        action_html = ""
        thumb_html = ""
        if is_image:
            action_html = f" <a href=\"/download?path={quote(target_path)}\">[download]</a>"
            thumb_src = f"/thumb?path={quote(target_path)}"
            thumb_html = (
                f"<br><a href=\"/preview?path={quote(target_path)}\">"
                f"<img src=\"{thumb_src}\" alt=\"{name}\"></a>"
            )
        rows.append(f"<li>{link}{action_html} <em>({type_text}{size_text}{time_text})</em>{thumb_html}</li>")

    items = "\n".join(rows) or "<li>(empty)</li>"

    paging_html = ""
    if paging:
        total = paging.get("total")
        returned = paging.get("returned")
        offset = paging.get("offset")
        next_offset = paging.get("next_offset")
        base = f"/file?path={quote(path)}" if path else "/file"
        sep = "&" if "?" in base else "?"
        parts = [
            f"<div><strong>Total:</strong> {total}, <strong>Shown:</strong> {returned}, <strong>Offset:</strong> {offset}</div>"
        ]
        if (offset or 0) > 0:
            prev_offset = max(0, offset - returned)
            parts.append(f"<a href=\"{base}{sep}offset={prev_offset}\">Prev</a>")
        if next_offset is not None:
            parts.append(f"<a href=\"{base}{sep}offset={next_offset}\">Next</a>")
        paging_html = "<div style=\"margin:8px 0\">" + " | ".join(parts) + "</div>"

    return (
        "<!doctype html><html><head><meta charset=\"utf-8\">"
        f"<title>{title}</title>"
        "<style>body{font-family:sans-serif;margin:16px}ul{padding-left:20px}em{color:#555}img{max-width:160px;max-height:160px;border:1px solid #ddd;margin-top:4px}</style>"
        "</head><body>"
        f"<h2>{title}</h2>"
        f"<div><strong>Path:</strong> {path}</div>"
        f"{paging_html}"
        "<ul>" + items + "</ul>"
        "</body></html>"
    )


@_app.route("/preview")
def preview_file():
    subpath = request.args.get("path")
    full_path = _normalize_media_path(subpath)
    if not full_path or not os.path.isfile(full_path):
        return ("not found", 404)
    if not _is_image(full_path):
        return ("preview only supports images", 400)

    try:
        return send_file(full_path, as_attachment=False, conditional=True)
    except Exception:
        return ("error", 500)


@_app.route("/download")
def download_file():
    subpath = request.args.get("path")
    full_path = _normalize_media_path(subpath)
    if not full_path or not os.path.isfile(full_path):
        return ("not found", 404)

    # Always force attachment: click on files/images should download.
    try:
        return send_file(
            full_path,
            as_attachment=True,
            download_name=os.path.basename(full_path),
            conditional=True,
        )
    except Exception:
        return ("error", 500)


@_app.route("/api/gallery/delete", methods=["POST"])
def gallery_delete():
    """Delete a list of media files by path."""
    data = request.get_json(silent=True) or {}
    paths = data.get("paths", [])
    if not isinstance(paths, list) or not paths:
        return jsonify(ok=False, error="no paths"), 400

    # 非本机访问时验证操作密码
    client_ip = request.remote_addr or ""
    is_local = client_ip in ("127.0.0.1", "::1", "localhost")
    if not is_local:
        provided = str(data.get("password", ""))
        expected = _gallery_password()
        if provided != expected:
            return jsonify(ok=False, error="wrong_password"), 403

    deleted, failed = [], []

    import glob as _glob

    for subpath in paths:
        full_path = _normalize_media_path(subpath)
        if not full_path:
            failed.append({"path": str(subpath), "error": "invalid path"})
            continue
        # 文件已不存在 → 视为已删除成功（可能被其他操作或上次 FUSE 软删除处理过）
        if not os.path.isfile(full_path):
            deleted.append(subpath)
            continue
        try:
            basename = os.path.basename(full_path)
            os.remove(full_path)
            # Android 11+ FUSE 软删除：unlink() 把文件改名为 .trashed-{ts}-{basename}
            # 如果原文件本身就是 .trashed- 文件则不需要再 glob
            if not basename.startswith(".trashed-"):
                dirname = os.path.dirname(full_path)
                for trashed in _glob.glob(os.path.join(dirname, f".trashed-*-{basename}")):
                    try:
                        os.remove(trashed)
                    except Exception:
                        pass
            deleted.append(subpath)
        except FileNotFoundError:
            # FUSE 的 unlink 会把文件 rename 为 .trashed-*，原路径随即消失
            # 无论 isfile 缓存如何，FileNotFoundError 意味着文件已不在原路径 → 视为删除成功
            basename = os.path.basename(full_path)
            if not basename.startswith(".trashed-"):
                dirname = os.path.dirname(full_path)
                for trashed in _glob.glob(os.path.join(dirname, f".trashed-*-{basename}")):
                    try:
                        os.remove(trashed)
                    except Exception:
                        pass
            deleted.append(subpath)
        except Exception as e:
            failed.append({"path": str(subpath), "error": str(e)})

    # 实时广播已删除的文件给所有 SSE 客户端
    if deleted:
        _sse_broadcast({"type": "deleted", "paths": deleted})

    return jsonify(ok=True, deleted=deleted, failed=failed)


@_app.route("/thumb")
def thumb():
    subpath = request.args.get("path")
    full_path = _normalize_media_path(subpath)
    if not full_path or not os.path.isfile(full_path):
        return ("not found", 404)
    try:
        with Image.open(full_path) as img:
            img.thumbnail(THUMB_SIZE)
            buf = io.BytesIO()
            img.convert("RGB").save(buf, format="JPEG", quality=75)
        return (_app.response_class(buf.getvalue(), mimetype="image/jpeg"))
    except Exception:
        return ("error", 500)


@_app.route("/file")
def file_list():
    subpath = request.args.get("path")
    try:
        limit = int(request.args.get("limit", "500"))
    except (TypeError, ValueError):
        limit = 500
    limit = max(1, min(limit, 5000))

    try:
        offset = int(request.args.get("offset", "0"))
    except (TypeError, ValueError):
        offset = 0
    offset = max(0, offset)

    if not subpath:
        # Dynamically list actual root contents first; fallback to predefined media dirs.
        result = _safe_list_dir(MEDIA_ROOT, max_entries=limit, offset=offset)
        if result["ok"]:
            return _render_dir_page(
                "Media root listing",
                MEDIA_ROOT,
                result["entries"],
                paging={
                    "total": result.get("total", 0),
                    "returned": result.get("returned", 0),
                    "offset": result.get("offset", 0),
                    "next_offset": result.get("next_offset"),
                },
            )

        entries = [
            {"name": name, "is_dir": True, "size": None}
            for name in MEDIA_DIRS
        ]
        return _render_dir_page("Media directories (fallback)", MEDIA_ROOT, entries)

    full_path = _normalize_media_path(subpath)
    if not full_path:
        return _render_dir_page("Invalid path", subpath, [], "Path is outside media root")

    result = _safe_list_dir(full_path, max_entries=limit, offset=offset)
    if not result["ok"]:
        return _render_dir_page("Error", full_path, [], result.get("error"))

    return _render_dir_page(
        "Directory listing",
        full_path,
        result["entries"],
        paging={
            "total": result.get("total", 0),
            "returned": result.get("returned", 0),
            "offset": result.get("offset", 0),
            "next_offset": result.get("next_offset"),
        },
    )


class _IPv6ThreadedWSGIServer(ThreadedWSGIServer):
    address_family = socket.AF_INET6

    def server_bind(self):
        if hasattr(socket, "IPPROTO_IPV6") and hasattr(socket, "IPV6_V6ONLY"):
            try:
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            except OSError:
                pass
        super().server_bind()


def _serve_wsgi(server):
    server.serve_forever()


def _start_listener(host, port, server_cls):
    server = server_cls(host, port, _app, WSGIRequestHandler)
    thread = threading.Thread(
        target=_serve_wsgi,
        args=(server,),
        daemon=True,
        name=f"flask-{host}-{port}",
    )
    thread.start()
    _server_instances.append(server)
    _server_threads.append(thread)


def _run():
    listeners = []
    errors = []

    try:
        _start_listener("0.0.0.0", SERVER_PORT, ThreadedWSGIServer)
        listeners.append("ipv4=0.0.0.0")
    except OSError as exc:
        errors.append(f"ipv4: {exc}")

    try:
        _start_listener("::", SERVER_PORT, _IPv6ThreadedWSGIServer)
        listeners.append("ipv6=::")
    except OSError as exc:
        errors.append(f"ipv6: {exc}")

    if not listeners:
        raise RuntimeError("failed to bind Flask server: " + "; ".join(errors))

    return listeners, errors


def start_server():
    global _started
    with _lock:
        if _started:
            return "already_running"
        listeners, errors = _run()
        _started = True

    status = "started(" + ", ".join(listeners) + ")"
    if errors:
        status += " warnings=" + "; ".join(errors)
    return status
