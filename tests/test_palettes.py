"""Numerical, Qt offscreen and simulated editor integration tests."""
import colorsys
import json
import os
import sys
import time
import unittest
from types import SimpleNamespace, ModuleType
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import QPointF, QCoreApplication, QEvent, Qt, QTimer
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QImage
import dcp_app as ui
import dcp_core as core
from dcp_lighting import LightingOrbComp, PRESETS
from dcp_palette_math import chroma_limit, luma_color, orb_color
from csp_companion import CompanionWorker, MAX_U32

APP = QApplication.instance() or QApplication([])


class MathTests(unittest.TestCase):
    def test_tab_window_and_profiles(self):
        from dcp_tabs import tab_window, next_name, remap_profiles
        for count in range(1,25):
            for active in range(count):
                for cap in (1,4,8):
                    for offset in (0,10,24):
                        lo,hi = tab_window(count,active,cap,offset)
                        self.assertTrue(0<=lo<=active<hi<=count)
                        self.assertLessEqual(hi-lo,cap)
        self.assertEqual(next_name([{"name":"1"},{"name":"3"}]),"2")
        self.assertEqual(remap_profiles({"a":0,"b":2},1,True),{"a":0,"b":3})
        self.assertEqual(remap_profiles({"a":0,"b":1,"c":3},1,False),{"a":0,"c":2})
        from dcp_hotkeys import ACTIONS
        self.assertIn(("panel_24","Панель 24"),ACTIONS)

    def test_rec601_fixed_luma(self):
        rng = np.random.default_rng(42)
        L = rng.uniform(0, 100, 10000)
        H = rng.uniform(0, 360, 10000)
        C = rng.uniform(0, 200, 10000)
        rgb, actual = luma_color(L, C, H, "rec601")
        self.assertTrue(np.all((rgb >= 0) & (rgb <= 1)))
        y = rgb @ np.array([.299, .587, .114])*100
        self.assertLess(float(np.max(abs(y-L))), .002)
        q = np.round(rgb*255)/255
        self.assertLess(float(np.max(abs(q @ np.array([.299,.587,.114])*100-L))), .2)
        self.assertTrue(np.all(actual <= C+1e-8))

    def test_cielab_fixed_lightness(self):
        rng = np.random.default_rng(24)
        L = rng.uniform(.01, 99.99, 1500)
        H = rng.uniform(0, 360, 1500)
        rgb, _ = luma_color(L, .8, H, "cielab", relative=True)
        self.assertTrue(np.all((rgb >= 0) & (rgb <= 1)))
        self.assertLess(float(np.max(abs(core.rgb2lab(rgb)[...,0]-L))), .001)

    def test_full_zero_chroma_and_endpoints(self):
        for metric in ("rec601", "cielab"):
            rgb, actual = luma_color(50, 0, np.arange(0,360,10), metric, relative=True)
            self.assertTrue(np.allclose(rgb[:,0], rgb[:,1], atol=2e-6))
            self.assertTrue(np.allclose(rgb[:,0], rgb[:,2], atol=2e-6))
            self.assertTrue(np.all(actual == 0))
            for L, want in ((0,0), (100,1)):
                rgb, _ = luma_color(L, 1, np.arange(0,360,10), metric, relative=True)
                self.assertTrue(np.allclose(rgb, want, atol=2e-6))

    def test_relative_gamut_boundary(self):
        for metric in ("rec601","cielab"):
            H = np.arange(0,360,5)
            rgb, C = luma_color(40, 1, H, metric, relative=True)
            self.assertTrue(np.allclose(C,chroma_limit(40,H,metric)))
            distance = np.minimum(rgb.min(-1), 1-rgb.max(-1))
            self.assertLess(float(distance.max()), .0001)

    def test_orb_scalar_equals_texture(self):
        colors = ((.6,.2,.3),(1,.9,.7),(.1,.2,.35),(.3,.8,.7))
        axis = np.linspace(-1,1,31)
        x,y = np.meshgrid(axis,axis)
        for mode in ("linear","oklab"):
            img = orb_color(x,y,*colors,mode=mode,saturation=1.8)
            self.assertTrue(np.isfinite(img).all())
            self.assertTrue(np.all((img>=0)&(img<=1)))
            for row,col in ((15,15),(10,22),(28,15),(0,0)):
                self.assertTrue(np.allclose(img[row,col],orb_color(x[row,col],y[row,col],
                    *colors,mode=mode,saturation=1.8),atol=1e-8))

    def test_orb_anchors_and_direction(self):
        base, light, shadow, reflection = (.4,.2,.1), (1.,.8,.4), (.05,.1,.2), (.4,.6,.7)
        for mode in ("linear","oklab"):
            args = dict(base=base,light=light,shadow=shadow,reflection=reflection,
                        direction=(1,0),ambient=0,mode=mode)
            np.testing.assert_allclose(orb_color(1,0,**args), light, atol=2e-6)
            np.testing.assert_allclose(orb_color(-1,0,**args), shadow, atol=2e-6)
            np.testing.assert_allclose(orb_color(0,0,**args), base, atol=2e-6)
            args["direction"] = (-1,0)
            np.testing.assert_allclose(orb_color(-1,0,**args), light, atol=2e-6)
            args["contrast"] = 0
            np.testing.assert_allclose(orb_color(-1,0,**args), base, atol=2e-6)
            args["saturation"] = 0
            gray = orb_color(.2,.3,**args)
            self.assertLess(float(np.ptp(gray)), 2e-6)

    def test_orb_reflection_and_saturated_gamut(self):
        base, light, shadow, reflection = (1,0,0),(1,1,0),(0,0,1),(0,1,0)
        a = orb_color(-1,0,base,light,shadow,reflection,direction=(1,0),ambient=0)
        b = orb_color(-1,0,base,light,shadow,reflection,direction=(1,0),ambient=1)
        self.assertGreater(float(np.linalg.norm(a-b)), .1)
        c = orb_color(.3,.4,base,light,shadow,reflection,saturation=2)
        self.assertTrue(np.all((c>=0)&(c<=1)))


class WidgetTests(unittest.TestCase):
    def setUp(self):
        self.state = core.ColorState()
        self.panel = SimpleNamespace(state=self.state, body_width=lambda: 260)
        core.LUMA_METRIC["value"] = "rec601"

    def tearDown(self):
        for widget in QApplication.topLevelWidgets():
            widget.close()
            widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        APP.processEvents()

    def _render(self, w):
        # Explicit paint device works in offscreen Qt, unlike grabbing a hidden top-level window.
        w.show()
        APP.processEvents()
        im = QImage(w.size(), QImage.Format_ARGB32_Premultiplied)
        im.fill(Qt.transparent)
        w.render(im)
        self.assertFalse(im.isNull())
        return im

    def test_luma_projection_marker_lock_and_full(self):
        w = ui.LumaComp(self.panel, {})
        w.resize(260,w.heightFor(260))
        w._select(50, 200, 10)
        self.assertLess(abs(core.luma_of(self.state.color())-50), .002)
        actual = w._lch()
        self.assertAlmostEqual(w.C, actual[1], places=3)
        w._lock(True)
        self.state.set_color((.1,.1,.1), "external")
        self.assertEqual(w.L,50)
        self.assertIsNone(w._marker(w._area()))
        w._drag = "map"
        w._apply(w._area().center(),True)
        w._drag = None
        self.assertAlmostEqual(core.luma_of(self.state.color()),50,places=2)
        self.assertIsNotNone(w._marker(w._area()))
        w._toggle()
        w._select(50,0,50,True)
        self.assertEqual(w.fraction,0)
        self.assertLess(float(np.ptp(self.state.color())),1e-6)
        self.assertFalse(w._image().isNull())
        im = self._render(w)
        self.assertGreater(im.pixelColor(w._area().center().toPoint()).alpha(), 0)
        clone = ui.LumaComp(self.panel,json.loads(json.dumps(w.opts)))
        self.assertTrue(clone.locked)
        self.assertEqual(clone.L,50)
        self.assertEqual(clone.view,"full")
        w._lock(False)
        self.state.set_color((.3,.3,.3),"external")
        self.assertAlmostEqual(w.L,30,places=3)

    def test_focus_mask_uses_straight_alpha(self):
        w = ui.LumaComp(self.panel,{})
        w.resize(260,w.heightFor(260))
        w._select(50,0,0)
        img = w._image()
        self.assertEqual(img.format(),QImage.Format_RGBA8888)
        self.assertEqual(img.pixelColor(0,0).alpha(),0)
        self.assertEqual(img.pixelColor(90,90).alpha(),255)
        self.assertLess(abs(img.pixelColor(90,90).red()-128),2)

    def test_orb_presets_and_persistence(self):
        w = ui.make_comp(self.panel,{"key":"lighting_orb"})
        self.assertIsInstance(w,LightingOrbComp)
        w.resize(260,w.heightFor(260))
        self.assertFalse(w._texture().isNull())
        im = self._render(w)
        self.assertGreater(im.pixelColor(w._sphere().center().toPoint()).alpha(), 0)
        base = w.opts["base"]
        w._preset(PRESETS["Закат"])
        self.assertEqual(w.opts["base"],base)
        w._drag = "pick"
        w._apply(w._sphere().center(),True)
        w._drag = None
        np.testing.assert_allclose(self.state.color(),w._sample(0,0))
        self.assertEqual(w.opts["base"],base)
        self.state.set_color((0,1,0),"external")
        self.assertEqual(w.opts["base"],base)
        w._drag = "direction"
        w._apply(w._sphere().topLeft(),True)
        w._drag = None
        self.assertLessEqual(np.linalg.norm(w.opts["direction"]),1+1e-9)
        self.assertEqual(w.opts["base"],base)
        clone = LightingOrbComp(self.panel,json.loads(json.dumps(w.opts)))
        self.assertEqual(clone.opts,w.opts)
        np.testing.assert_allclose(clone._sample(.2,.1),w._sample(.2,.1))

    def test_window_drag_and_show_home(self):
        from PySide6.QtWidgets import QWidget
        from PySide6.QtCore import QPoint
        class Panel(ui.FloatingPanel):
            def __init__(self):
                QWidget.__init__(self)
                self.layouts = [{"name":"1","items":[]}]
                self.cur = 0
                self._tab_capacity = 8
                self._tab_offset = 0
                self._drag_off = None
                self.popped = False
                self.cfg = {}
                self._leave = QTimer(self, singleShot=True)
                self.pinned_pos = QPoint(5,5)
                self.resize(360,500)
        w = Panel()
        w.show()
        APP.processEvents()
        w.move(50,60)
        before = w.pos()
        w._show_home()
        self.assertEqual(w.pos(),before)
        pos = w.card_rect().center()
        event = SimpleNamespace(position=lambda:pos,button=lambda:Qt.LeftButton,
                                globalPosition=lambda:pos,accept=lambda:None)
        w.mousePressEvent(event)
        self.assertIsNone(w._drag_off)
        pos = w.card_rect().topLeft()+QPointF(30,10)
        w.mousePressEvent(event)
        self.assertIsNotNone(w._drag_off)
        event.buttons = lambda:Qt.NoButton
        w.mouseMoveEvent(event)
        self.assertIsNone(w._drag_off)
        self.assertEqual(w.pos(),before)
        with patch.object(QApplication, "mouseButtons", return_value=Qt.MiddleButton):
            self.assertFalse(w._interacting())
        with patch.object(QApplication, "mouseButtons", return_value=Qt.LeftButton):
            self.assertTrue(w._interacting())

    def test_many_tabs(self):
        from PySide6.QtWidgets import QWidget
        from dcp_tabs import tab_window
        class Panel(ui.FloatingPanel):
            def __init__(self):
                QWidget.__init__(self)
                self.layouts = [{"name":str(i+1),"items":[]} for i in range(24)]
                self.cur = 23
                self._tab_capacity = 8
                self._tab_offset = 0
                self._drag_off = None
                self.popped = False
                self.cfg = {}
                self._leave = QTimer(self, singleShot=True)
                self.resize(360,500)
        w = Panel()
        entries = w._tab_entries()
        self.assertIn(23,[i for i,r in entries])
        self.assertNotIn("add",[i for i,r in entries])
        self.assertTrue(all(r.bottom()<=w.height() for i,r in entries))
        w.cur = 0
        w.layouts.pop()
        entries = w._tab_entries()
        self.assertIn(0,[i for i,r in entries])
        self.assertIn("add",[i for i,r in entries])
        self.assertTrue(all(r.bottom()<=w.height() for i,r in entries))
        self._render(w)

    def test_preview_keeps_options(self):
        preview = ui.Preview(self.panel,[{"key":"luma"},{"key":"lighting_orb"}])
        self.assertIn("opts",preview.items[0])
        preview.items[0]["opts"]["locked"] = True
        preview.items[1]["opts"]["contrast"] = 1.4
        preview.rebuild()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        APP.processEvents()
        self.assertTrue(preview.items[0]["opts"]["locked"])
        self.assertEqual(preview.items[1]["opts"]["contrast"],1.4)


class SyncTests(unittest.TestCase):
    def test_csp_hsv_wire_round_trip(self):
        w = CompanionWorker(["127.0.0.1"],1,"test",0)
        rgb = (.21,.72,.44)
        w.set_color(rgb,1,False)
        p = w._pending
        self.assertEqual(p["ColorIndex"],1)
        self.assertFalse(p["IsColorTransparent"])
        hsv = tuple(p["HSVColor"+k]/MAX_U32 for k in "HSV")
        np.testing.assert_allclose(colorsys.hsv_to_rgb(*hsv),rgb,atol=2e-9)
        received = []
        w.colorReceived.connect(received.append)
        msg = {"detail":{"HSVColorMainH":p["HSVColorH"],"HSVColorMainS":p["HSVColorS"],
                         "HSVColorMainV":p["HSVColorV"],"CurrentColorIndex":0}}
        w._absorb(msg)
        self.assertEqual(received,[])  # pending local color beats stale poll
        w._pending = None
        w._quiet_until = time.monotonic()+1
        w._absorb(msg)
        self.assertEqual(received,[])
        w._quiet_until = 0
        w._absorb(msg)
        self.assertEqual(len(received),1)
        np.testing.assert_allclose(colorsys.hsv_to_rgb(*received[0]["main"]),rgb,atol=2e-9)

    def test_pending_color_ack_and_stale_replies(self):
        w = CompanionWorker(["127.0.0.1"],1,"test",0)
        seen = []
        w.colorReceived.connect(seen.append)
        def msg(rgb, index=0):
            h,s,v = colorsys.rgb_to_hsv(*rgb)
            return {"detail":{"HSVColorMainH":round(h*MAX_U32),
                "HSVColorMainS":round(s*MAX_U32),"HSVColorMainV":round(v*MAX_U32),
                "CurrentColorIndex":index}}
        old, new, later = (.2,.3,.4), (.7,.2,.1), (.1,.8,.2)
        rev = w.set_color(new,0)
        w._take_color()
        w._retry_at = 0
        w._absorb(msg(old))
        self.assertEqual(seen,[])
        self.assertIsNotNone(w._pending)
        w._take_color()
        w._absorb(msg(new))
        self.assertEqual(len(seen),1)
        self.assertEqual(seen[0]["revision"],rev)
        w._absorb(msg(later))
        self.assertEqual(len(seen),2)
        w.set_color(new,0)
        w._take_color()
        target, revision, _ = w._await_color
        w._await_color = (target,revision,time.monotonic()-1)
        w._absorb(msg(old))
        w._absorb(msg(old))
        self.assertEqual(len(seen),2)
        w._absorb(msg(later))
        self.assertEqual(len(seen),3)

    def test_queued_csp_reply_cannot_revert_local_edit(self):
        state = core.ColorState()
        link = core.CSPLink(state)
        link.worker = SimpleNamespace(set_color=lambda *args: 7)
        link.connected = True
        state.set_color((.7,.2,.1),"orb")
        d = {"main":(.4,.8,.5),"sub":(0,0,1),"index":0,"transparent":False}
        link._on_csp_color(dict(d,revision=6))
        np.testing.assert_allclose(state.color(),(.7,.2,.1))
        link._on_csp_color(dict(d,revision=7))
        np.testing.assert_allclose(state.color(),colorsys.hsv_to_rgb(.4,.8,.5))

    def test_color_state_csp_no_echo_and_local_send(self):
        state = core.ColorState()
        link = core.CSPLink(state)
        calls = []
        link.worker = SimpleNamespace(set_color=lambda *args: calls.append(args))
        link.connected = True
        state.set_color((.2,.3,.4), "luma")
        self.assertEqual(len(calls),1)
        link._on_csp_color({"main":(.4,.8,.5),"sub":(0,0,1),"index":0,"transparent":False})
        self.assertEqual(len(calls),1)
        np.testing.assert_allclose(state.color(),colorsys.hsv_to_rgb(.4,.8,.5))

    def test_photoshop_rgb_output(self):
        state = core.ColorState()
        state.set_color((.2,.4,.6))
        ps = SimpleNamespace()
        solid = SimpleNamespace(RGB=SimpleNamespace())
        package = ModuleType("win32com")
        package.client = ModuleType("win32com.client")
        package.client.GetActiveObject = lambda _: ps
        package.client.Dispatch = lambda _: solid
        with patch.dict(sys.modules,{"win32com":package,"win32com.client":package.client}), \
             patch.object(sys,"platform","win32"):
            ui.ps_set(state)
        self.assertIs(ps.ForegroundColor,solid)
        self.assertEqual((solid.RGB.Red,solid.RGB.Green,solid.RGB.Blue),(51,102,153))


if __name__ == "__main__":
    unittest.main()
