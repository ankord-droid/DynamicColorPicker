"""Lighting Orb: editable lighting anchors, pick any point on the sphere."""
import math
import colorsys

import numpy as np
from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import QPainter, QColor, QPen
from PySide6.QtWidgets import QPushButton, QMenu, QColorDialog, QInputDialog

import dcp_app as ui
from dcp_core import from_hex, to_hex, to_qcolor, np_to_qimage
from dcp_palette_math import orb_color


# Presets change lighting, never replace the object's local color.
PRESETS = {
    "Нейтральный": ("#F5F5F5", "#34373D", "#8995A3"),
    "Солнце": ("#FFF0C9", "#444A78", "#82ACCE"),
    "Закат": ("#FFC38B", "#503B72", "#A87587"),
    "Лампа": ("#FFDAA0", "#403D55", "#887E69"),
    "Луна": ("#B8D5FF", "#24283F", "#566A8C"),
    "Неон": ("#FF80DA", "#343063", "#45B6CE"),
}
ANCHORS = (("shadow", "Тень"), ("base", "Основа"), ("light", "Свет"))


class LightingOrbComp(ui.Comp):
    KEY = "lighting_orb"

    def __init__(self, app, opts=None):
        super().__init__(app, opts)
        defaults = dict(base=to_hex(self.state.color()), light="#F7E5D5",
                        shadow="#353B50", reflection="#8296B0",
                        direction=[-.4, -.5], contrast=1., saturation=1.,
                        ambient=.15, mode="oklab", active="base", point=None,
                        presets={})
        for k, v in defaults.items():
            self.opts.setdefault(k, v)
        for k in ("base", "light", "shadow", "reflection"):
            if not isinstance(self.opts[k], str) or from_hex(self.opts[k]) is None:
                self.opts[k] = defaults[k]
        for k, hi in (("contrast", 2), ("saturation", 2), ("ambient", 1)):
            self.opts[k] = float(np.clip(self.opts[k], 0, hi))
        if self.opts["mode"] not in ("linear", "oklab"):
            self.opts["mode"] = "oklab"
        if self.opts["active"] not in ("base", "light", "shadow"):
            self.opts["active"] = "base"
        for k in ("direction", "point"):
            v = self.opts[k]
            if v is not None:
                try:
                    self.opts[k] = list(self._unit(*v))
                except (TypeError, ValueError):
                    self.opts[k] = defaults[k]
        if self.opts["direction"] is None:
            self.opts["direction"] = defaults["direction"]
        self._image = self._key = None
        self._drag = None
        self._before = None
        self._pos = QPointF()
        self.menu_btn = QPushButton("···", self)
        self.menu_btn.setObjectName("tbtn")
        self.menu_btn.setFocusPolicy(Qt.NoFocus)
        self.menu_btn.setToolTip("Освещение, рефлексы и пресеты")
        self.menu_btn.clicked.connect(self._menu)
        self.setToolTip("ЛКМ на сфере — цвет кисти; ПКМ или Shift+ЛКМ — направление света.\n"
                        "ЛКМ на образце — редактировать тон; ПКМ — выбрать точный цвет.")
        self.state.changed.connect(self._repaint)

    @staticmethod
    def _unit(x, y):
        x, y = float(x), float(y)
        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError("invalid point")
        r = max(1., math.hypot(x, y))
        return x/r, y/r

    def heightFor(self, w):
        return w + 160

    def resizeEvent(self, e):
        self.menu_btn.setGeometry(self.width()-30, 0, 30, 24)

    def _sphere(self):
        side = min(self.width()-12, self.height()-160)
        return QRectF((self.width()-side)/2, 27, side, side)

    def _anchors(self):
        y = self._sphere().bottom()+7
        w = self.width()/3
        return [(k, label, QRectF(i*w+3, y, w-6, 40))
                for i, (k, label) in enumerate(ANCHORS)]

    def _bar(self, key):
        y = self._sphere().bottom()+61 + ("hue", "saturation", "contrast").index(key)*30
        return QRectF(9, y, self.width()-18, 9)

    def _render_args(self):
        o = self.opts
        return dict(base=from_hex(o["base"]), light=from_hex(o["light"]),
                    shadow=from_hex(o["shadow"]), reflection=from_hex(o["reflection"]),
                    direction=o["direction"], contrast=o["contrast"],
                    saturation=o["saturation"], ambient=o["ambient"], mode=o["mode"])

    def _sample(self, x, y):
        return orb_color(x, y, **self._render_args())

    def _texture(self):
        o = self.opts
        # Picking uses the cached full texture; lighting drags use a smaller preview.
        n = 129 if self._drag not in (None, "pick") else max(181, min(321, int(self._sphere().width())))
        key = (n, o["base"], o["light"], o["shadow"], o["reflection"],
               tuple(o["direction"]), o["contrast"], o["saturation"],
               o["ambient"], o["mode"])
        if key != self._key:
            axis = np.linspace(-1, 1, n)
            x, y = np.meshgrid(axis, axis)
            rgb = self._sample(x, y)
            alpha = (x*x+y*y <= 1)[..., None].astype(float)
            self._image = np_to_qimage(np.concatenate([rgb, alpha], -1))
            self._key = key
        return self._image

    def _at(self, pos):
        r = self._sphere()
        return self._unit((pos.x()-r.center().x())/(r.width()/2),
                          (pos.y()-r.center().y())/(r.height()/2))

    def _inside(self, pos):
        r = self._sphere()
        return math.hypot(pos.x()-r.center().x(), pos.y()-r.center().y()) <= r.width()/2

    def _dot(self, point):
        r = self._sphere()
        return QPointF(r.center().x()+point[0]*r.width()/2,
                       r.center().y()+point[1]*r.height()/2)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.setPen(ui.DIM)
        p.drawText(QRectF(3, 0, self.width()-36, 24), Qt.AlignVCenter | Qt.AlignLeft,
                   "Сфера освещения")
        r = self._sphere()
        p.drawImage(r, self._texture())
        if self._drag == "direction":
            p.setPen(QPen(QColor("#FFFFFF"), 1.5, Qt.DashLine))
            p.drawEllipse(self._dot(self.opts["direction"]), 8, 8)
        if self.opts["point"] is not None:
            m = self._dot(self.opts["point"])
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(0,0,0,160), 3))
            p.drawEllipse(m, 7, 7)
            p.setPen(QPen(QColor("#F4F6FB"), 1.5))
            p.drawEllipse(m, 7, 7)
        for key, label, cell in self._anchors():
            center = QPointF(cell.center().x(), cell.top()+12)
            p.setBrush(QColor(self.opts[key]))
            p.setPen(QPen(ui.ACCENT if key == self.opts["active"] else ui.LINE, 2))
            p.drawEllipse(center, 11, 11)
            p.setPen(ui.TXT if key == self.opts["active"] else ui.DIM)
            p.drawText(QRectF(cell.left(), cell.top()+24, cell.width(), 16),
                       Qt.AlignCenter, label)
        h, s, v = colorsys.rgb_to_hsv(*from_hex(self.opts[self.opts["active"]]))
        h = getattr(self, "_hue", {}).get(self.opts["active"], h) if s < 1e-6 else h
        for key, label, val, stops in (
                ("hue", "Оттенок", h, [QColor.fromHsvF(i/12, 1, 1) for i in range(13)]),
                ("saturation", f"Насыщенность {self.opts['saturation']*100:.0f}%",
                 self.opts["saturation"]/2, [QColor("#888888"), QColor(self.opts[self.opts["active"]])]),
                ("contrast", f"Контраст {self.opts['contrast']*100:.0f}%",
                 self.opts["contrast"]/2, [QColor(self.opts["base"]), QColor(self.opts["shadow"])])):
            bar = self._bar(key)
            p.setPen(ui.DIM)
            p.drawText(QRectF(8, bar.top()-16, self.width()-16, 15),
                       Qt.AlignVCenter | Qt.AlignLeft, label)
            ui.draw_bar(p, bar, stops, val)
        if self._drag == "pick" and self._before is not None:
            ui.draw_compare(p, self._pos, self.state.color(), self._before, self.rect())
        p.end()

    def _pick_color(self, key):
        label = dict(ANCHORS + (("reflection", "Рефлекс"),)).get(key, key)
        c = QColorDialog.getColor(QColor(self.opts[key]), self, label)
        if c.isValid():
            self.opts[key] = c.name().upper()
            self.update()

    def _use_current(self, key):
        self.opts[key] = to_hex(self.state.color())
        self.update()

    def _anchor_menu(self, key, at):
        m = QMenu(self)
        m.addAction("Выбрать цвет…", lambda: self._pick_color(key))
        m.addAction("Взять текущий цвет кисти", lambda: self._use_current(key))
        m.addAction("Отправить образец в кисть", lambda: self.state.set_color(from_hex(self.opts[key]), self))
        m.exec(at)

    def _set_mode(self, mode):
        self.opts["mode"] = mode
        self.update()

    def _preset(self, colors):
        self.opts.update(zip(("light", "shadow", "reflection"), colors))
        self.update()

    def _save_preset(self):
        name, ok = QInputDialog.getText(self, "Пресет", "Название:")
        if ok and name.strip():
            # Reassign rather than mutate nested opts shared with old layouts.
            keys = ("base", "light", "shadow", "reflection", "direction",
                    "contrast", "saturation", "ambient", "mode")
            self.opts["presets"] = dict(self.opts.get("presets", {}))
            self.opts["presets"][name.strip()] = {k: self.opts[k] for k in keys}

    def _apply_preset(self, name):
        self.opts.update(self.opts["presets"][name])
        self.update()

    def _remove_preset(self, name):
        self.opts["presets"] = {k:v for k,v in self.opts["presets"].items() if k != name}

    def _ambient(self):
        v, ok = QInputDialog.getDouble(self, "Рефлекс", "Интенсивность, %:",
                                       self.opts["ambient"]*100, 0, 100, 0)
        if ok:
            self.opts["ambient"] = v/100
            self.update()

    def _reset_direction(self):
        self.opts["direction"] = [-.4, -.5]
        self.update()

    def _menu(self):
        m = QMenu(self)
        for key, label in ANCHORS + (("reflection", "Рефлекс"),):
            sub = m.addMenu(label)
            sub.addAction("Выбрать цвет…", lambda _=False,k=key: self._pick_color(k))
            sub.addAction("Взять текущий цвет кисти", lambda _=False,k=key: self._use_current(k))
        m.addAction("Интенсивность рефлекса…", self._ambient)
        m.addAction("Сбросить направление света", self._reset_direction)
        mode = m.addMenu("Смешивание")
        for key, label in (("oklab", "OKLab"), ("linear", "Линейный RGB")):
            ac = mode.addAction(label)
            ac.setCheckable(True)
            ac.setChecked(self.opts["mode"] == key)
            ac.triggered.connect(lambda _=False,k=key: self._set_mode(k))
        pr = m.addMenu("Освещение")
        for name, colors in PRESETS.items():
            pr.addAction(name, lambda _=False,c=colors: self._preset(c))
        pr.addSeparator()
        pr.addAction("Сохранить свой пресет…", self._save_preset)
        for name in sorted(self.opts.get("presets", {})):
            sub = pr.addMenu(name)
            sub.addAction("Применить", lambda _=False,n=name: self._apply_preset(n))
            sub.addAction("Удалить", lambda _=False,n=name: self._remove_preset(n))
        m.exec(self.menu_btn.mapToGlobal(self.menu_btn.rect().bottomLeft()))

    def _apply(self, pos, commit=False):
        self._pos = pos
        if self._drag in ("pick", "direction"):
            x, y = self._at(pos)
            if self._drag == "direction":
                self.opts["direction"] = [x, y]
            else:
                self.opts["point"] = [x, y]
                self.state.set_color(self._sample(x,y), self, commit)
        elif self._drag in ("hue", "saturation", "contrast"):
            r = self._bar(self._drag)
            t = float(np.clip((pos.x()-r.left())/r.width(), 0, 1))
            if self._drag == "hue":
                key = self.opts["active"]
                h, s, v = colorsys.rgb_to_hsv(*from_hex(self.opts[key]))
                if not hasattr(self, "_hue"):
                    self._hue = {}
                self._hue[key] = t % 1
                self.opts[key] = to_hex(colorsys.hsv_to_rgb(t % 1, s, v))
            else:
                self.opts[self._drag] = t*2
        self.update()

    def mousePressEvent(self, e):
        pos = e.position()
        for key, label, rect in self._anchors():
            if rect.contains(pos):
                self.opts["active"] = key
                self.update()
                if e.button() == Qt.RightButton:
                    self._anchor_menu(key, e.globalPosition().toPoint())
                return
        if self._inside(pos):
            if e.button() == Qt.RightButton or (e.button() == Qt.LeftButton and e.modifiers() & Qt.ShiftModifier):
                self._drag = "direction"
            elif e.button() == Qt.LeftButton:
                self._drag = "pick"
                self._before = self.state.color()
        elif e.button() == Qt.LeftButton:
            for key in ("hue", "saturation", "contrast"):
                if self._bar(key).adjusted(-6,-6,6,6).contains(pos):
                    self._drag = key
                    break
        if self._drag:
            self._apply(pos)

    def mouseDoubleClickEvent(self, e):
        for key, label, rect in self._anchors():
            if rect.contains(e.position()) and e.button() == Qt.LeftButton:
                self._pick_color(key)
                return

    def mouseMoveEvent(self, e):
        if self._drag:
            self._apply(e.position())

    def mouseReleaseEvent(self, e):
        if self._drag:
            self._apply(e.position(), True)
            self._drag = None
            self.update()

    def adjust(self, step, pos):
        key = "saturation" if self._bar("saturation").adjusted(-8,-8,8,8).contains(pos) else "contrast"
        self.opts[key] = float(np.clip(self.opts[key]+.05*step, 0, 2))
        self.update()
        return True


ui.EXTRA_COMPONENTS[LightingOrbComp.KEY] = LightingOrbComp
for group, entries in ui.COMPONENTS:
    if group == "Color Tools":
        entries.append((LightingOrbComp.KEY, "Сфера освещения", "◉"))
        break
else:
    ui.COMPONENTS.append(("Живопись", [(LightingOrbComp.KEY, "Сфера освещения", "◉")]))
