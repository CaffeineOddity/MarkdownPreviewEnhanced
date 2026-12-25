"""Unified logging for MarkdownPreviewEnhanced.

所有写入 ST 控制台的输出都由 DEBUG 门控:发版包 (DEBUG=False) 不打印任何东西,
日志只写文件;开发态 (master DEBUG=True) 或用户在设置里开 ``"debug": true`` 时才打印。
release.sh 打 tag 前会把本文件改成 DEBUG 为假。
"""
import datetime
import os

# release.sh 发版时改为 False;master 开发保持 True。
DEBUG = False
DEBUG_PATH = "~/Downloads/MarkdownPreviewEnhanced/debug.log"
_PREFIX = "[MarkdownPreviewEnhanced]"
_SETTINGS_FILE = "MarkdownPreviewEnhanced.sublime-settings"
_ON_CHANGE_KEY = "mpe_log_settings"
_PATH = None

# 缓存由主线程在 plugin_loaded / add_on_change 回调中更新，避免任何后台线程
# 打日志时跨线程调用 Sublime API（若主线程正等待内部锁会触发 AB-BA 死锁）。
# 结构：(debug_override: bool | None, default_log_path: str | None)
_SETTINGS_CACHE = (None, None)


def set_path(path):
    """设置 debug.log 路径。None 则下次写入时再解析。"""
    global _PATH
    _PATH = path


def sync_settings():
    """从 Sublime 设置刷新缓存（仅在主线程调用，如 plugin_loaded / add_on_change）。"""
    global _SETTINGS_CACHE
    debug_override = None
    default_log_path = None
    try:
        import sublime
        s = sublime.load_settings(_SETTINGS_FILE)
        if s.has("debug"):
            debug_override = bool(s.get("debug"))
    except Exception:
        pass
    try:
        from . import config
        default_log_path = config.debug_log_path()
    except Exception:
        pass
    _SETTINGS_CACHE = (debug_override, default_log_path)


def init_settings():
    """在 plugin_loaded 中初始化日志设置缓存并订阅设置变更。"""
    sync_settings()
    try:
        import sublime
        s = sublime.load_settings(_SETTINGS_FILE)
        s.clear_on_change(_ON_CHANGE_KEY)
        s.add_on_change(_ON_CHANGE_KEY, sync_settings)
    except Exception:
        pass


def clear_settings_listener():
    """在 plugin_unloaded 中注销设置变更监听，避免插件重载后残留回调。"""
    try:
        import sublime
        s = sublime.load_settings(_SETTINGS_FILE)
        s.clear_on_change(_ON_CHANGE_KEY)
    except Exception:
        pass


def _want_debug():
    debug_override, _default_log_path = _SETTINGS_CACHE
    if debug_override is not None:
        return debug_override
    return DEBUG


def _file_path():
    """DEBUG=True 时统一写到 ~/Downloads/MarkdownPreviewEnhanced/debug.log,
    方便开发期查看。发版时 DEBUG=False,走已缓存的 config.debug_log_path() 路径。
    用户设置 "debug": true 时也走 Downloads 路径。
    """
    if _PATH:
        return _PATH
    debug_override, default_log_path = _SETTINGS_CACHE
    want_debug = DEBUG if debug_override is None else debug_override
    if want_debug:
        return os.path.expanduser(DEBUG_PATH)
    if default_log_path:
        return default_log_path
    return os.path.expanduser(DEBUG_PATH)


def clear():
    """Truncate the debug log file (called on plugin_loaded)."""
    try:
        path = _file_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("")
    except Exception:
        pass


def _write_file(msg):
    try:
        path = _file_path()
        ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:12]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (ts, msg))
    except Exception:
        if _want_debug():
            print("write_log failed")


def _emit(msg):
    if _want_debug():
        print("%s %s" % (_PREFIX, msg))
    _write_file(msg)


def info(msg):
    """写日志文件;DEBUG 打开时才打印到控制台。"""
    _emit(msg)


def error(msg):
    """写日志文件;DEBUG 打开时才打印到控制台(失败与异常)。"""
    _emit(msg)


def debug(msg):
    """详细跟踪;DEBUG 打开时才写文件并打印。"""
    if _want_debug():
        _emit(msg)
