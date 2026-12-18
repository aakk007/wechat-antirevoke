# -*- coding: utf-8 -*-
"""
微信防撤回补丁 —— 界面（PySide6 / 液态玻璃）

三层玻璃：
  底层  内容卡     近乎不透明的白，只托住文字，不让背景透上来
  中层  磨砂       菜单、弹窗、下拉，透一点背景但看得出是后压上去的
  顶层  液态玻璃   按钮、选择框、标题按钮，靠细亮边和一点高光读成玻璃

底层逻辑全部复用 wechat_antirevoke.py。
"""
import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
from ctypes import wintypes

from PySide6.QtCore import (Property, QEasingCurve, QEvent, QObject, QPoint,
                            QPointF, QPropertyAnimation, QRectF, Qt, QTimer, QUrl,
                            Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QFontMetrics, QIcon,
                           QLinearGradient, QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QAbstractButton, QApplication, QDialog,
                               QHBoxLayout, QLabel, QMenu, QVBoxLayout, QWidget)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wechat_antirevoke as core

APP_NAME = "微信防撤回"
VERSION = "v2.12"
TITLE = APP_NAME + " " + VERSION
FONT = "Microsoft YaHei UI"

# 更新源：GitHub Releases（tag 形如 v2.2，资产名任意）
UPDATE_REPO = "aakk007/wechat-antirevoke"
UPDATE_API = "https://api.github.com/repos/%s/releases/latest" % UPDATE_REPO
REPO_PAGE = "https://github.com/%s" % UPDATE_REPO
RELEASES_PAGE = "https://github.com/%s/releases/latest" % UPDATE_REPO

S1, S2, S3, S4, S5 = 4, 8, 12, 16, 24
FS_TITLE, FS_VALUE, FS_BODY, FS_HINT = 15, 14, 12, 11
R_WIN, R_CARD, R_CTRL = 16, 12, 9

INK = QColor(26, 28, 30)
INK2 = QColor(74, 79, 85)
INK3 = QColor(138, 144, 153)
DIM = QColor(160, 166, 174)
OK = QColor(15, 123, 79)
WARN = QColor(180, 97, 31)
BAD = QColor(176, 48, 48)


# ------------------------------------------------------------------ Win32 玻璃
def _accent(hwnd, state=4, tint=(255, 255, 255, 120)):
    """state: 3=blur 4=acrylic 5=亚克力；tint=(r,g,b,a)。"""
    try:
        class ACCENT(ctypes.Structure):
            _fields_ = [("state", ctypes.c_int), ("flags", ctypes.c_int),
                        ("color", ctypes.c_uint), ("anim", ctypes.c_int)]

        class DATA(ctypes.Structure):
            _fields_ = [("attr", ctypes.c_int), ("data", ctypes.c_void_p),
                        ("size", ctypes.c_size_t)]

        r, g, b, al = tint
        accent = ACCENT(state, 2, (al << 24) | (b << 16) | (g << 8) | r, 0)
        data = DATA(19, ctypes.cast(ctypes.byref(accent), ctypes.c_void_p),
                    ctypes.sizeof(accent))
        fn = ctypes.windll.user32.SetWindowCompositionAttribute
        return bool(fn(wintypes.HWND(hwnd), ctypes.byref(data)))
    except Exception:
        return False


def _round_corners(hwnd, pref=2):
    try:
        v = ctypes.c_int(pref)
        return ctypes.windll.dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd), 33, ctypes.byref(v), ctypes.sizeof(v)) == 0
    except Exception:
        return False


def glassify(widget, tint=(255, 255, 255, 120)):
    hwnd = int(widget.winId())
    ok = _accent(hwnd, 4, tint)
    _round_corners(hwnd)
    return ok


# ------------------------------------------------------------------ 绘制小件
def rounded(rect, r):
    p = QPainterPath()
    p.addRoundedRect(rect, r, r)
    return p


def softwrap(text):
    r"""在 / \ . - 后面插零宽空格，长路径和 URL 也能换行，不会把弹窗撑宽。"""
    out = []
    for ch in str(text):
        out.append(ch)
        if ch in "/\\.-":
            out.append("\u200b")
    return "".join(out)


def hairline(p, path, top=42, bottom=14):
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, top), 1))
    p.drawPath(path)
    p.setPen(QPen(QColor(0, 0, 0, bottom), 1))
    p.drawPath(path)


class GlassButton(QAbstractButton):
    def __init__(self, text, primary=False, parent=None, pad=18, height=32,
                 ghost=False):
        super().__init__(parent)
        self.setText(text)
        self.primary = primary
        self.ghost = ghost
        self._hover = 0.0
        self._down = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(height)
        f = QFont(FONT)
        f.setPixelSize(FS_BODY)
        self.setFont(f)
        self._pad = pad
        self._fit()
        self._anim = QPropertyAnimation(self, b"hover", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

    def _fit(self):
        w = QFontMetrics(self.font()).horizontalAdvance(self.text()) + self._pad * 2
        self.setFixedWidth(max(56, w))

    def setText(self, t):
        super().setText(t)
        if hasattr(self, "_pad"):
            self._fit()

    def get_hover(self):
        return self._hover

    def set_hover(self, v):
        self._hover = v
        self.update()

    hover = Property(float, get_hover, set_hover)

    def _animate(self, to):
        if not self.isEnabled():
            return
        self._anim.stop()
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(to)
        self._anim.start()

    def enterEvent(self, e):
        self._animate(1.0)

    def leaveEvent(self, e):
        self._down = False
        self._animate(0.0)

    def changeEvent(self, e):
        super().changeEvent(e)
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._down = True
            self.update()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self._down = False
        self.update()
        super().mouseReleaseEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = rounded(r, R_CTRL)
        h = self._hover
        on = self.isEnabled()

        if self.ghost:
            base = int(46 * h)
        else:
            base = (132 + int(70 * h)) if on else 58
        if self._down:
            base -= 20
        if base > 0:
            g = QLinearGradient(0, r.top(), 0, r.bottom())
            g.setColorAt(0.0, QColor(255, 255, 255, base))
            g.setColorAt(1.0, QColor(255, 255, 255, max(0, base - 40)))
            p.fillPath(path, g)
        if self.primary and on:
            p.fillPath(path, QColor(15, 123, 79, 16 + int(12 * h)))

        if not self.ghost:
            p.save()
            p.setClipPath(path)
            sheen = QLinearGradient(0, r.top(), 0, r.top() + 14)
            sheen.setColorAt(0.0, QColor(255, 255, 255, 150 + int(60 * h)))
            sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillRect(QRectF(r.left(), r.top(), r.width(), 14), sheen)
            p.restore()

        top_a = (60 + int(90 * h)) if self.ghost else (175 if on else 70)
        hairline(p, path, top=top_a, bottom=10 if self.ghost else 16)
        p.setFont(self.font())
        col = OK if self.primary else (INK2 if self.ghost else INK)
        if not on:
            col = QColor(INK.red(), INK.green(), INK.blue(), 88)
        p.setPen(col)
        p.drawText(self.rect(), Qt.AlignCenter, self.text())


class IconButton(QAbstractButton):
    def __init__(self, kind, parent=None):
        super().__init__(parent)
        self.kind = kind
        self._hover = 0.0
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(26, 26)
        self._anim = QPropertyAnimation(self, b"hover", self)
        self._anim.setDuration(120)

    def get_hover(self):
        return self._hover

    def set_hover(self, v):
        self._hover = v
        self.update()

    hover = Property(float, get_hover, set_hover)

    def enterEvent(self, e):
        self._anim.stop()
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def leaveEvent(self, e):
        self._anim.stop()
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(0.0)
        self._anim.start()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = rounded(r, 7)
        if self._hover > 0.01:
            p.fillPath(path, QColor(255, 255, 255, int(115 * self._hover)))
            hairline(p, path, top=140, bottom=0)
        p.setPen(QPen(QColor(INK2.red(), INK2.green(), INK2.blue(),
                             int(150 + 90 * self._hover)), 1.3))
        c = r.center()
        if self.kind == "min":
            p.drawLine(QPointF(c.x() - 5.5, c.y() + 0.5), QPointF(c.x() + 5.5, c.y() + 0.5))
        elif self.kind == "more":
            p.setBrush(QPen(QColor(INK2.red(), INK2.green(), INK2.blue(),
                                   int(160 + 80 * self._hover)), 1).color())
            p.setPen(Qt.NoPen)
            for dx in (-4.5, 0, 4.5):
                p.drawEllipse(QPointF(c.x() + dx, c.y()), 1.3, 1.3)
        else:
            p.drawLine(QPointF(c.x() - 5, c.y() - 5), QPointF(c.x() + 5, c.y() + 5))
            p.drawLine(QPointF(c.x() + 5, c.y() - 5), QPointF(c.x() - 5, c.y() + 5))


def system_proxy():
    """读 Windows 的代理设置；读不到就直连。国内几乎都要走这个。"""
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings")
        if not winreg.QueryValueEx(key, "ProxyEnable")[0]:
            return None
        server = str(winreg.QueryValueEx(key, "ProxyServer")[0] or "")
        if not server:
            return None
        if "=" in server:
            parts = {}
            for bit in server.split(";"):
                if "=" in bit:
                    k, v = bit.split("=", 1)
                    parts[k.strip().lower()] = v.strip()
            server = parts.get("https") or parts.get("http") or ""
        if not server:
            return None
        if not server.lower().startswith("http"):
            server = "http://" + server
        return server
    except Exception:
        return None


def open_url(url, timeout=15, ua="wechat-antirevoke"):
    """urllib 请求，自动带上系统代理。"""
    proxy = system_proxy()
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, headers={"User-Agent": ua,
                                               "Accept": "application/vnd.github+json"})
    return opener.open(req, timeout=timeout)


def ver_key(s):
    """把 v2.1 / 2.1.0 变成可比较的 4 元组。"""
    out = []
    for piece in str(s).lstrip("vV").replace("-", ".").split("."):
        out.append(int(piece) if piece.isdigit() else 0)
    while len(out) < 4:
        out.append(0)
    return tuple(out[:4])


class LinkLabel(QLabel):
    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._url = None
        self._handler = None
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("color: rgb(15,123,79);")

    def set_url(self, url):
        self._url = url

    def set_handler(self, fn):
        self._handler = fn

    def enterEvent(self, e):
        self.setStyleSheet("color: rgb(10,100,64);")

    def leaveEvent(self, e):
        self.setStyleSheet("color: rgb(15,123,79);")

    def mouseReleaseEvent(self, e):
        if self._handler:
            self._handler()
        elif self._url:
            QDesktopServices.openUrl(QUrl(self._url))


# ------------------------------------------------------------------ 下拉
class GlassPopup(QWidget):
    picked = Signal(int)

    def __init__(self, items, parent=None):
        super().__init__(None, Qt.Popup | Qt.FramelessWindowHint |
                         Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.items = list(items)
        self.cur = 0
        self.hover = -1
        self.setMouseTracking(True)
        self.setFixedSize(240, len(self.items) * 30 + S2)
        f = QFont(FONT)
        f.setPixelSize(FS_BODY)
        self.setFont(f)

    def show_at(self, pos, cur):
        self.cur = cur
        self.move(pos)
        self.show()
        glassify(self, (255, 255, 255, 128))

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = rounded(r, R_CARD)
        p.fillPath(path, QColor(252, 253, 254, 216))
        hairline(p, path, top=195, bottom=24)
        for i, text in enumerate(self.items):
            row = QRectF(r.left() + S1, r.top() + S1 / 2 + i * 30,
                         r.width() - S2, 30)
            if i == self.hover:
                p.fillPath(rounded(row, 7), QColor(255, 255, 255, 195))
            p.setPen(OK if i == self.cur else INK)
            p.drawText(row.adjusted(12, 0, -12, 0),
                       Qt.AlignVCenter | Qt.AlignLeft, text)

    def mouseMoveEvent(self, e):
        i = int((e.position().y() - S1 / 2) // 30)
        i = i if 0 <= i < len(self.items) else -1
        if i != self.hover:
            self.hover = i
            self.update()

    def mouseReleaseEvent(self, e):
        i = int((e.position().y() - S1 / 2) // 30)
        if 0 <= i < len(self.items):
            self.picked.emit(i)
        self.close()


class SelectField(QWidget):
    changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items = []
        self._index = 0
        self._hover = 0.0
        self._popup = None
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(30)
        self.setFixedWidth(200)
        f = QFont(FONT)
        f.setPixelSize(FS_VALUE)
        self.setFont(f)
        self._anim = QPropertyAnimation(self, b"hover", self)
        self._anim.setDuration(130)

    def get_hover(self):
        return self._hover

    def set_hover(self, v):
        self._hover = v
        self.update()

    hover = Property(float, get_hover, set_hover)

    def set_items(self, items, index=0):
        self._items = list(items)
        self._index = max(0, min(index, len(items) - 1)) if items else 0
        fm = QFontMetrics(self.font())
        w = max([fm.horizontalAdvance(t) for t in self._items] + [0]) + 56
        self.setFixedWidth(max(180, min(360, w)))
        self.update()

    def current_index(self):
        return self._index

    def enterEvent(self, e):
        self._anim.stop()
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def leaveEvent(self, e):
        self._anim.stop()
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(0.0)
        self._anim.start()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = rounded(r, R_CTRL - 1)
        base = 118 + int(70 * self._hover)
        g = QLinearGradient(0, r.top(), 0, r.bottom())
        g.setColorAt(0, QColor(255, 255, 255, base))
        g.setColorAt(1, QColor(255, 255, 255, max(26, base - 36)))
        p.fillPath(path, g)
        hairline(p, path, top=170, bottom=18)
        text = self._items[self._index] if self._items else "—"
        p.setFont(self.font())
        p.setPen(INK if self.isEnabled() else INK3)
        p.drawText(r.adjusted(12, 0, -30, 0), Qt.AlignVCenter | Qt.AlignLeft, text)
        c = QPointF(r.right() - 15, r.center().y() - 1)
        p.setPen(QPen(QColor(INK3.red(), INK3.green(), INK3.blue(), 210), 1.3))
        p.drawLine(QPointF(c.x() - 4, c.y()), QPointF(c.x(), c.y() + 4))
        p.drawLine(QPointF(c.x(), c.y() + 4), QPointF(c.x() + 4, c.y()))

    def mouseReleaseEvent(self, e):
        if not self._items:
            return
        pop = GlassPopup(self._items, self)
        pop.picked.connect(self._pick)
        pop.setFixedWidth(self.width())
        pop.show_at(self.mapToGlobal(QPoint(0, self.height() + 6)), self._index)
        self._popup = pop

    def _pick(self, i):
        if i == self._index:
            return
        self._index = i
        self.update()
        self.changed.emit(i)


# ------------------------------------------------------------------ 内容卡
class ContentCard(QWidget):
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = rounded(r, R_CARD)
        g = QLinearGradient(0, r.top(), 0, r.bottom())
        g.setColorAt(0, QColor(255, 255, 255, 253))
        g.setColorAt(1, QColor(251, 252, 253, 250))
        p.fillPath(path, g)
        hairline(p, path, top=150, bottom=16)


class Row(QWidget):
    def __init__(self, label, value="", label_w=40, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(S3)
        lb = QLabel(label)
        f = QFont(FONT)
        f.setPixelSize(FS_BODY)
        lb.setFont(f)
        lb.setStyleSheet("color: rgb(138,144,153);")
        lb.setFixedWidth(label_w)
        lb.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        lay.addWidget(lb)
        self.value = QLabel(value)
        f2 = QFont(FONT)
        f2.setPixelSize(FS_BODY)
        self.value.setFont(f2)
        self.value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.value, 1)
        self.set_value(value)

    def set_value(self, text, color=None):
        if text.startswith("<"):
            self.value.setTextFormat(Qt.RichText)
            self.value.setText(text)
            return
        self.value.setTextFormat(Qt.PlainText)
        self.value.setText(text)
        c = color or INK
        self.value.setStyleSheet("color: rgb(%d,%d,%d);" % (c.red(), c.green(), c.blue()))


# ------------------------------------------------------------------ 玻璃弹窗
class GlassDialog(QDialog):
    def __init__(self, title, lines, parent=None, ok="好", cancel=None, accent_ok=False):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self.result_code = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(S4, S3 + 2, S4, S3 + 2)
        lay.setSpacing(S1 + 2)

        t = QLabel(title)
        ft = QFont(FONT)
        ft.setPixelSize(FS_VALUE + 3)
        ft.setWeight(QFont.Weight.DemiBold)
        t.setFont(ft)
        t.setStyleSheet("color: rgb(26,28,30);")
        lay.addWidget(t)

        for ln in lines:
            v = QLabel(softwrap(ln))
            fv = QFont(FONT)
            fv.setPixelSize(FS_BODY)
            v.setFont(fv)
            v.setWordWrap(True)
            v.setStyleSheet("color: rgb(74,79,85);")
            lay.addWidget(v)

        lay.addSpacing(S1)
        btns = QHBoxLayout()
        btns.setSpacing(S2)
        btns.addStretch(1)
        if cancel:
            b = GlassButton(cancel)
            b.clicked.connect(self.reject)
            btns.addWidget(b)
        okb = GlassButton(ok, primary=accent_ok)
        okb.clicked.connect(self._accept)
        btns.addWidget(okb)
        lay.addLayout(btns)

        # 尺寸受主窗约束：宽度留边，高度不超过主窗
        pw = parent.width() if parent is not None else 640
        ph = parent.height() if parent is not None else 480
        self._cap_h = max(120, ph - 64)
        self.setFixedWidth(max(300, min(400, pw - 96)))
        self.adjustSize()
        if self.height() > self._cap_h:
            self.setFixedHeight(self._cap_h)

    def add_extra(self, widget):
        """在按钮行上面插一个额外控件（链接之类）。"""
        lay = self.layout()
        btn_row = lay.itemAt(lay.count() - 1).layout()
        lay.insertWidget(lay.count() - 1, widget)
        btn_row.setContentsMargins(0, 0, 0, 0)

    def _accept(self):
        self.result_code = True
        self.accept()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = rounded(r, R_CARD + 2)
        p.fillPath(path, QColor(252, 253, 254, 228))
        hairline(p, path, top=205, bottom=26)

    def showEvent(self, e):
        super().showEvent(e)
        self._center_on_parent()
        glassify(self, (255, 255, 255, 118))

    def _center_on_parent(self):
        p = self.parentWidget()
        if p is None:
            return
        pc = p.frameGeometry().center()
        g = self.frameGeometry()
        self.move(pc.x() - g.width() // 2, pc.y() - g.height() // 2)

    def mousePressEvent(self, e):
        self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        d = getattr(self, "_drag", None)
        if d is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - d)

    def mouseReleaseEvent(self, e):
        self._drag = None

    @staticmethod
    def note(parent, title, lines, ok="好"):
        d = GlassDialog(title, lines, parent, ok=ok)
        d.exec()
        return d

    @staticmethod
    def ask(parent, title, lines, ok="继续", cancel="取消", accent=True):
        d = GlassDialog(title, lines, parent, ok=ok, cancel=cancel, accent_ok=accent)
        d.exec()
        return d.result_code


# ------------------------------------------------------------------ 主窗口
class Bridge(QObject):
    stat = Signal(object)
    done = Signal()
    fail = Signal(str)
    update = Signal(object)
    downloaded = Signal(object)


class App(QWidget):
    def __init__(self, auto=None):
        super().__init__()
        self.auto = auto
        self._reopen = True
        self.setWindowTitle(TITLE)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(660, 312)

        self.cands = []
        self.dll = None
        self.pe = None
        self.info = None
        self.err = None
        self.state = "unknown"
        self.pids = []
        self.mem = "unknown"
        self.dll_choice = None
        self.busy = False
        self._drag = None

        self.bridge = Bridge()
        self.bridge.stat.connect(self.on_stat)
        self.bridge.done.connect(self.on_done)
        self.bridge.fail.connect(self.on_fail)
        self.bridge.update.connect(self.on_update)
        self.bridge.downloaded.connect(self.on_downloaded)
        self._update_url = None
        self._clean_old()

        self._build()
        self._scan()
        QTimer.singleShot(1200, lambda: self._check_update(False))

    def _logo(self):
        """标题前的小图标：打包后从临时解包目录取，源码运行时取同级目录。"""
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        png = os.path.join(base, "app.png")
        if not os.path.exists(png):
            return None
        pm = QPixmap(png)
        if pm.isNull():
            return None
        lb = QLabel()
        lb.setPixmap(pm.scaled(20, 20, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        lb.setFixedSize(20, 20)
        return lb

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(S5, S3, S5, S4)
        root.setSpacing(0)

        head = QHBoxLayout()
        head.setSpacing(S2)
        head.setContentsMargins(S1, S1, 0, 0)
        logo = self._logo()
        if logo is not None:
            head.addWidget(logo)
            head.addSpacing(S2)
        t = QLabel(APP_NAME)
        ft = QFont(FONT)
        ft.setPixelSize(FS_TITLE)
        ft.setWeight(QFont.Weight.DemiBold)
        t.setFont(ft)
        t.setStyleSheet("color: rgb(26,28,30);")
        head.addWidget(t)
        head.addStretch(1)
        self.lb_ver = QLabel(VERSION)
        fv = QFont(FONT)
        fv.setPixelSize(FS_HINT)
        self.lb_ver.setFont(fv)
        self.lb_ver.setStyleSheet("color: rgb(170,176,184);")
        head.addWidget(self.lb_ver)
        head.addSpacing(S1)
        self.b_more = IconButton("more")
        self.b_more.setToolTip("更多")
        self.b_more.clicked.connect(self._menu_from_button)
        head.addWidget(self.b_more)
        self.b_min = IconButton("min")
        self.b_min.clicked.connect(self.showMinimized)
        head.addWidget(self.b_min)
        self.b_close = IconButton("close")
        self.b_close.clicked.connect(self.close)
        head.addWidget(self.b_close)
        root.addLayout(head)
        root.addSpacing(S3)

        self.card = ContentCard()
        cl = QVBoxLayout(self.card)
        cl.setContentsMargins(S5, S5, S5, S5)
        cl.setSpacing(S4)

        vrow = QHBoxLayout()
        vrow.setSpacing(S3)
        lbv = QLabel("版本")
        fl = QFont(FONT)
        fl.setPixelSize(FS_BODY)
        lbv.setFont(fl)
        lbv.setFixedWidth(40)
        lbv.setStyleSheet("color: rgb(138,144,153);")
        vrow.addWidget(lbv)
        self.sel = SelectField()
        self.sel.changed.connect(self.on_pick_version)
        vrow.addWidget(self.sel)
        vrow.addStretch(1)
        self.btn_browse = GlassButton("选择文件…", pad=14, height=30)
        self.btn_browse.clicked.connect(self.browse)
        vrow.addWidget(self.btn_browse)
        cl.addLayout(vrow)

        self.row_path = Row("位置", "")
        cl.addWidget(self.row_path)
        self.row_state = Row("状态", "读取中…")
        cl.addWidget(self.row_state)

        self.lb_hint = QLabel("")
        fh = QFont(FONT)
        fh.setPixelSize(FS_HINT)
        self.lb_hint.setFont(fh)
        self.lb_hint.setStyleSheet("color: rgb(170,176,184);")
        self.lb_hint.setWordWrap(True)
        cl.addWidget(self.lb_hint)

        root.addWidget(self.card)
        root.addStretch(1)
        root.addSpacing(S3)

        bar = QHBoxLayout()
        bar.setSpacing(S2)
        self.lb_support = QLabel("")
        fs = QFont(FONT)
        fs.setPixelSize(FS_HINT)
        self.lb_support.setFont(fs)
        self.lb_support.setStyleSheet("color: rgb(170,176,184);")
        bar.addWidget(self.lb_support)
        fu = QFont(FONT)
        fu.setPixelSize(FS_HINT)
        bar.addSpacing(S3)
        self.lb_update = LinkLabel("检查更新")
        self.lb_update.setFont(fu)
        self.lb_update.set_url(RELEASES_PAGE)
        self.lb_update.set_handler(lambda: self._check_update(True))
        bar.addWidget(self.lb_update)
        self.lb_repo = LinkLabel("GitHub")
        self.lb_repo.setFont(fu)
        self.lb_repo.set_url(RELEASES_PAGE)
        bar.addSpacing(S2)
        bar.addWidget(self.lb_repo)
        self.lb_repo.setToolTip(REPO_PAGE)
        bar.addStretch(1)
        self.btn_detail = GlassButton("详情", pad=13, ghost=True)
        self.btn_detail.clicked.connect(self.details)
        bar.addWidget(self.btn_detail)
        self.btn_restore = GlassButton("还原", pad=13, ghost=True)
        self.btn_restore.clicked.connect(self.restore_permanent)
        bar.addWidget(self.btn_restore)
        self.btn_go = GlassButton("安装补丁", primary=True, pad=20)
        self.btn_go.clicked.connect(self.install)
        bar.addWidget(self.btn_go)
        root.addLayout(bar)

        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.context_menu)
        for w in self.findChildren(QWidget):
            w.installEventFilter(self)

        self.lb_support.setText("适配 " + core.support_range())

    # ---------------------------------------------------------------- 玻璃与窗
    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(20, lambda: glassify(self, (252, 253, 254, 104)))
        if self.auto:
            QTimer.singleShot(500, self._auto_run)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = rounded(r, R_WIN)
        p.fillPath(path, QColor(250, 251, 252, 108))
        # 整块玻璃的顶光：上沿一条柔光，往下 60px 化开
        p.save()
        p.setClipPath(path)
        top = QLinearGradient(0, r.top(), 0, r.top() + 60)
        top.setColorAt(0.0, QColor(255, 255, 255, 120))
        top.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(QRectF(r.left(), r.top(), r.width(), 60), top)
        p.restore()
        hairline(p, path, top=215, bottom=32)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.position().y() < 44:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            e.accept()

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)
            e.accept()

    def mouseReleaseEvent(self, e):
        self._drag = None

    # ---------------------------------------------------------------- 右键
    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.ContextMenu:
            self.open_menu(ev.globalPos())
            return True
        return super().eventFilter(obj, ev)

    def context_menu(self, pos):
        self.open_menu(self.mapToGlobal(pos))

    def _menu_from_button(self):
        b = self.b_more
        self.open_menu(b.mapToGlobal(QPoint(b.width() - 6, b.height() + 2)))

    def open_menu(self, global_pos):
        m = QMenu(self)
        m.setAttribute(Qt.WA_TranslucentBackground)
        m.setStyleSheet("""
            QMenu { background: rgba(252,253,254,216); border: 1px solid rgba(255,255,255,0.78);
                    border-radius: 10px; padding: 6px; }
            QMenu::item { color: #1a1c1e; padding: 7px 24px 7px 14px; border-radius: 6px; }
            QMenu::item:selected { background: rgba(255,255,255,0.94); }
            QMenu::separator { height: 1px; background: rgba(0,0,0,0.07); margin: 5px 8px; }
        """)
        m.addAction("刷新", self._scan)
        m.addAction("选择 Weixin.dll…", self.browse)
        m.addSeparator()
        m.addAction("打开安装目录", self.open_dir)
        m.addAction("打开日志", self.open_log)
        m.addSeparator()
        act = m.addAction("补丁后自动重开微信")
        act.setCheckable(True)
        act.setChecked(self._reopen)
        act.toggled.connect(lambda v: setattr(self, "_reopen", bool(v)))
        tip = m.addAction("撤回提示加「已阻止」")
        tip.setCheckable(True)
        tip.setChecked(core.TIP_MODE)
        tip.toggled.connect(lambda v: setattr(core, "TIP_MODE", bool(v)))
        m.addSeparator()
        m.addAction("只打内存补丁（不重启微信）", self.patch_mem)
        m.addAction("从备份还原", self.restore_permanent)
        m.addSeparator()
        m.addAction("检查更新", lambda: self._check_update(True))
        m.addAction("打开 GitHub 页面", lambda: QDesktopServices.openUrl(QUrl(REPO_PAGE)))
        m.addAction("关于", self.about)
        m.aboutToShow.connect(
            lambda: QTimer.singleShot(0, lambda: glassify(m, (252, 253, 254, 130))))
        m.exec(global_pos)

    # ---------------------------------------------------------------- 扫描
    def _scan(self):
        self.row_state.set_value("读取中…", INK3)
        threading.Thread(target=self._scan_worker, args=(self.dll_choice,),
                         daemon=True).start()

    def _scan_worker(self, choice):
        try:
            cands = core.list_dlls()
        except Exception:
            cands = []
        try:
            dll = core.find_dll(choice)
            pe = core.PE(dll)
            info = core.locate(pe)
            state = "patched" if core.already_patched(pe, info) else "clean"
            err = None
        except SystemExit as e:
            dll = pe = info = None
            state, err = "unknown", str(e.code)
        except Exception:
            dll = pe = info = None
            state, err = "unknown", traceback.format_exc(limit=2)
        try:
            pids = list(core.iter_pids(core.PROC_NAMES)) if dll else []
        except Exception:
            pids = []
        mem = "unknown"
        if pids and info and info.get("b_rva") is not None:
            for pid in pids:
                base = core.find_module_base(pid)
                if not base:
                    continue
                h = core.k32.OpenProcess(core.PROCESS_ALL, False, pid)
                if not h:
                    continue
                try:
                    cur = core.mem_read(h, base + info["b_rva"], 7)
                finally:
                    core.k32.CloseHandle(h)
                if cur is None:
                    continue
                mem = "patched" if core.b_patched(cur) else "clean"
                break
        self.bridge.stat.emit(dict(cands=cands, dll=dll, pe=pe, info=info,
                                   state=state, pids=pids, mem=mem, err=err))

    def on_stat(self, d):
        self.cands = d["cands"] or []
        self.dll, self.pe, self.info = d["dll"], d["pe"], d["info"]
        self.state, self.pids, self.mem, self.err = (d["state"], d["pids"],
                                                     d["mem"], d["err"])
        self.render()

    def render(self):
        if self.cands:
            dup = {}
            for v, _p in self.cands:
                dup[v] = dup.get(v, 0) + 1
            labels = []
            for v, p in self.cands:
                if dup[v] == 1:
                    labels.append(v)
                else:
                    labels.append("%s · %s" % (v, os.path.basename(
                        os.path.dirname(os.path.dirname(p)))))
            idx = 0
            for i, (_v, p) in enumerate(self.cands):
                if p == self.dll:
                    idx = i
                    break
            self.sel.set_items(labels, idx)
        else:
            self.sel.set_items([], 0)

        if self.err:
            self.row_path.set_value("—")
            self.row_state.set_value("没有找到微信", BAD)
            self.lb_hint.setText(str(self.err).splitlines()[0])
            self.btn_go.setEnabled(False)
            self.btn_restore.setEnabled(False)
            return

        self.row_path.set_value(os.path.dirname(self.dll) if self.dll else "—")
        if self.state == "patched":
            head, tone = "已安装", "#0f7b4f"
        elif self.state == "clean":
            head, tone = "未安装", "#b4611f"
        else:
            head, tone = "读取中…", "#8a9099"
        tail = ("微信正在运行（%d 个进程）" % len(self.pids) if self.pids
                else "微信未运行")
        self.row_state.set_value(
            '<span style="color:%s">%s</span>'
            '<span style="color:#8a9099">　·　%s</span>' % (tone, head, tail))
        if self.state == "patched" and not self.pids:
            self.lb_hint.setText("补丁已经写进 DLL，打开微信就生效。")
        elif self.state == "patched" and self.mem == "clean":
            self.lb_hint.setText("微信这次加载的还是旧文件，重启一次微信即可。")
        else:
            self.lb_hint.setText("")
        self.sel.setEnabled(bool(self.cands))
        self.btn_go.setEnabled(not self.busy and self.state == "clean")
        self.btn_restore.setEnabled(not self.busy and bool(self.dll))

    # ---------------------------------------------------------------- 选版本
    def on_pick_version(self, i):
        if 0 <= i < len(self.cands):
            self.dll_choice = self.cands[i][1]
            self._scan()

    def browse(self):
        from PySide6.QtWidgets import QFileDialog
        start = os.path.dirname(self.dll) if self.dll else "C:\\"
        p, _ = QFileDialog.getOpenFileName(self, "选择 Weixin.dll", start,
                                           "Weixin.dll (Weixin.dll);;DLL (*.dll)")
        if not p:
            return
        self.cands = [(core.dll_version(p), p)] + [c for c in self.cands if c[1] != p]
        self.dll_choice = p
        self._scan()

    # ---------------------------------------------------------------- 动作
    def _set_busy(self, on, text=None):
        self.busy = on
        for b in (self.btn_go, self.btn_restore, self.btn_browse):
            b.setEnabled(not on)
        self.btn_go.setText(text or "安装补丁")
        if not on:
            self.render()

    def install(self):
        if self.busy or not self.info:
            return
        if self.state == "patched":
            GlassDialog.note(self, "已经装过了",
                             ["这个版本的补丁已经写进 DLL，不用重复装。",
                              "微信重启后如果失效，右键菜单里可以只打内存补丁。"])
            return
        if self.pids and not self._reopen:
            GlassDialog.note(self, "微信还在运行",
                             ["改 DLL 前要先退出微信。", "退出后回到这里再点一次。"])
            return
        lines = []
        if self.pids:
            lines.append("会先关掉微信，装完自动重新打开。")
            lines.append("没发出去的输入框内容会丢，聊天记录不受影响。")
        if not core.is_admin():
            lines.append("写安装目录需要管理员权限，系统会弹一次授权框。")
        lines.append("改之前会自动备份这个版本的 Weixin.dll。")
        if not GlassDialog.ask(self, "安装防撤回补丁", lines):
            return
        if not self._ensure_admin("patch"):
            return
        self._set_busy(True, "安装中…")
        threading.Thread(target=self._work_install, daemon=True).start()

    def _ensure_admin(self, action):
        if core.is_admin():
            return True
        arg = "--auto-patch" if action == "patch" else "--auto-restore"
        if core.relaunch_as_admin([arg], script=os.path.abspath(__file__)):
            QTimer.singleShot(150, self.close)
            return False
        GlassDialog.note(self, "没有提权", ["授权被取消，什么都没改。"])
        return False

    def _work_install(self):
        try:
            if self.pids:
                core.kill_wechat(lambda m: self.log(m))
            bak = core.patch_disk(self.info, self.pe, self.dll, lambda m: self.log(m))
            self.log("已备份 → %s" % bak)
            if self._reopen:
                core.start_wechat(self.dll)
                self.log("装好了，微信已重新打开。")
            else:
                self.log("装好了，打开微信即可。")
            self.bridge.done.emit()
        except SystemExit as e:
            self.bridge.fail.emit(str(e.code))
        except Exception:
            self.bridge.fail.emit(traceback.format_exc(limit=3))

    def patch_mem(self):
        if self.busy or not self.info or not self.pids:
            if not self.pids:
                GlassDialog.note(self, "微信没在运行", ["直接安装补丁更省事。"])
            return
        if not self._ensure_admin("patch"):
            return
        self._set_busy(True, "处理中…")
        threading.Thread(target=self._work_mem, daemon=True).start()

    def _work_mem(self):
        try:
            done, skipped, failed = core.patch_mem(self.info, lambda m: self.log(m))
            self.log("内存补丁：成功 %d，跳过 %d，失败 %d"
                     % (len(done), len(skipped), len(failed)))
            self.bridge.done.emit()
        except Exception:
            self.bridge.fail.emit(traceback.format_exc(limit=3))

    def restore_permanent(self):
        if self.busy or not self.dll:
            return
        if not GlassDialog.ask(self, "还原成原版",
                               ["用备份覆盖当前 Weixin.dll。",
                                "微信在运行的话会先关掉，还原后自动打开。"],
                               ok="还原", cancel="取消"):
            return
        if not self._ensure_admin("restore"):
            return
        self._set_busy(True, "还原中…")
        threading.Thread(target=self._work_restore, daemon=True).start()

    def _work_restore(self):
        try:
            if self.pids:
                core.kill_wechat(lambda m: self.log(m))
            core.restore(self.dll, lambda m: self.log(m))
            core.start_wechat(self.dll)
            self.log("已经还原成原版。")
            self.bridge.done.emit()
        except SystemExit as e:
            self.bridge.fail.emit(str(e.code))
        except Exception:
            self.bridge.fail.emit(traceback.format_exc(limit=3))

    def on_done(self):
        self._set_busy(False)
        self._scan()

    def on_fail(self, msg):
        self._set_busy(False)
        GlassDialog.note(self, "没成功", str(msg).splitlines()[:6])
        self._scan()

    def _auto_run(self):
        a, self.auto = self.auto, None
        if not self.info:
            self.auto = a
            QTimer.singleShot(300, self._auto_run)
            return
        if a == "patch":
            self.install()
        elif a == "restore":
            self.restore_permanent()

    # ---------------------------------------------------------------- 杂项
    def log(self, msg):
        try:
            os.makedirs(core.LOG_DIR, exist_ok=True)
            p = os.path.join(core.LOG_DIR, "gui-%s.log" % time.strftime("%Y%m%d"))
            with open(p, "a", encoding="utf-8") as f:
                f.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
        except Exception:
            pass
        self.lb_hint.setText(str(msg)[:150])

    def open_dir(self):
        d = os.path.dirname(self.dll) if self.dll else core.HERE
        try:
            os.startfile(d)
        except Exception:
            pass

    def open_log(self):
        p = os.path.join(core.LOG_DIR, "gui-%s.log" % time.strftime("%Y%m%d"))
        try:
            if not os.path.isfile(p):
                open(p, "a", encoding="utf-8").close()
            os.startfile(p)
        except Exception:
            pass

    # ---------------------------------------------------------------- 更新
    def _check_update(self, manual):
        threading.Thread(target=self._check_update_worker, args=(manual,),
                         daemon=True).start()

    def _check_update_worker(self, manual):
        info = None
        try:
            with open_url(UPDATE_API, timeout=8) as r:
                info = json.loads(r.read().decode("utf-8", "replace"))
        except Exception:
            info = None
        self.bridge.update.emit({"info": info, "manual": manual})

    def _reset_update_link(self):
        self._update_url = None
        self.lb_update.setText("检查更新")
        self.lb_update.set_url(RELEASES_PAGE)
        self.lb_update.set_handler(lambda: self._check_update(True))

    def on_update(self, d):
        info, manual = d.get("info"), d.get("manual")
        if not info:
            self._reset_update_link()
            if manual:
                GlassDialog.note(self, "检查更新",
                                 ["连不上 GitHub，过一会儿再试。",
                                  "也可以直接开 " + REPO_PAGE])
            return
        tag = str(info.get("tag_name") or "").strip()
        if not tag:
            return
        if ver_key(tag) > ver_key(VERSION):
            url = info.get("html_url") or RELEASES_PAGE
            for a in info.get("assets") or []:
                if str(a.get("name", "")).lower().endswith(".exe"):
                    url = a.get("browser_download_url") or url
                    break
            self._update_url = url
            self.lb_update.setText("v%s 已发布 · 点这里更新" % tag.lstrip("vV"))
            self.lb_update.set_url(url)
            self.lb_update.set_handler(self.download_update)
            self.lb_update.setVisible(True)
            if manual:
                GlassDialog.note(self, "检查更新",
                                 ["已经有 %s 了，点左下角「v%s 已发布 · 点这里更新」，"
                                  "会下载并自动替换。"
                                  % (tag.lstrip("vV"), tag.lstrip("vV"))])
        else:
            self._reset_update_link()
            if manual:
                GlassDialog.note(self, "检查更新", ["已经是最新的 %s。" % VERSION])

    # ---------------------------------------------------------------- 自更新
    def _clean_old(self):
        """上一次自我替换留下的 .old，能删就删。"""
        exe = sys.executable
        for p in (exe + ".old", exe + ".new"):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass

    def download_update(self):
        if not self._update_url:
            return
        self.lb_update.setText("正在下载新版…")
        threading.Thread(target=self._download_worker,
                         args=(self._update_url,), daemon=True).start()

    def _download_worker(self, url):
        tmp = os.path.join(tempfile.gettempdir(), "WeChatAntiRevoke-new.exe")
        ok = False
        try:
            with open_url(url, timeout=120) as r, open(tmp, "wb") as f:
                shutil.copyfileobj(r, f, 1 << 20)
            ok = os.path.getsize(tmp) > (2 << 20)
        except Exception:
            ok = False
        self.bridge.downloaded.emit({"ok": ok, "path": tmp})

    def on_downloaded(self, d):
        if not d.get("ok"):
            self.lb_update.setText("下载没成功 · 点这里重试")
            return
        if not getattr(sys, "frozen", False):
            GlassDialog.note(self, "源码模式", ["源码跑的时候不替换自己，直接 git pull。"])
            return
        if not GlassDialog.ask(self, "更新到新版",
                               ["新版已经下好了。",
                                "点「立刻更新」，窗口会关掉、程序替换成新版、然后自己打开。"]):
            self.lb_update.setText("已经下好 · 点这里更新")
            return
        self._swap_and_restart(d["path"])

    def _swap_and_restart(self, new_path):
        exe = sys.executable
        old = exe + ".old"
        try:
            if os.path.exists(old):
                os.remove(old)
            os.replace(exe, old)          # 运行中也能改名
        except Exception as e:
            GlassDialog.note(self, "替换没成功",
                             [str(e), "可以手动下载新版覆盖。"])
            return
        try:
            shutil.copy2(new_path, exe)
        except Exception as e:
            try:
                os.replace(old, exe)      # 回滚，保持能用
            except Exception:
                pass
            GlassDialog.note(self, "替换没成功", ["已回滚，程序没变。", str(e)])
            return
        try:
            subprocess.Popen([exe], close_fds=True)
        except Exception:
            pass
        self.close()

    def details(self):
        if not self.info:
            GlassDialog.note(self, "补丁详情", ["还没读到微信。"])
            return
        try:
            b = core.suffix_build(self.pe, self.info)
        except Exception:
            b = None
        ver = core.dll_version(self.dll)
        bp = core.build_params(dict(self.info, timedate=self.pe.timedate))
        head = "微信版本　%s（%s）" % (ver, "已适配" if bp else "只保留原文")
        if b and core.TIP_MODE:
            lines = [head,
                     "补丁点　0x%X　　代码洞　0x%X" % (self.info["b_rva"],
                                                       b["cave_rva"]),
                     "撤回提示　原文保留，提示带「已阻止」排在末尾"]
        else:
            lines = [head,
                     "补丁点　0x%X" % self.info["b_rva"],
                     "撤回提示　原文保留，不插入提示"]
        bak = os.path.join(core.BACKUP_DIR, "Weixin.dll.%s.bak" % ver)
        lines.append("备份　%s" % ("有，可还原" if os.path.isfile(bak) else "没有"))
        d = os.path.dirname(self.dll)
        if len(d) > 46:
            d = d[:14] + "…" + d[-28:]
        lines.append("文件　" + d)
        GlassDialog.note(self, "补丁详情", lines)

    def about(self):
        names = core.support_range()
        tip = ("撤回提示后面多一句「已阻止」（提示会排在会话末尾）。" if core.TIP_MODE
               else "不插入撤回提示，聊天看着像没撤回。")
        d = GlassDialog(APP_NAME + " " + VERSION,
                        ["对方撤回消息时，原文留在聊天记录里，",
                         tip,
                         "现在适配 " + names + "。",
                         "仓库：", REPO_PAGE,
                         "新版：", RELEASES_PAGE], self)
        lnk = LinkLabel("打开 GitHub 页面")
        fl = QFont(FONT)
        fl.setPixelSize(FS_BODY)
        lnk.setFont(fl)
        lnk.set_url(REPO_PAGE)
        d.add_extra(lnk)
        d.exec()


# ------------------------------------------------------------------ 入口
def main():
    auto = None
    if "--auto-patch" in sys.argv:
        auto = "patch"
    elif "--auto-restore" in sys.argv:
        auto = "restore"

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "WeChat.AntiRevoke.Patcher")
    except Exception:
        pass

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    f = QFont(FONT)
    f.setPixelSize(FS_BODY)
    app.setFont(f)

    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    ico = os.path.join(base, "app.ico")
    if os.path.exists(ico):
        app.setWindowIcon(QIcon(ico))

    w = App(auto=auto)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
