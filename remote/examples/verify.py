"""Run a pendulum and render via the NVIDIA EGL driver, even with no monitor."""

import os

os.environ["MUJOCO_GL"] = "egl"
from pathlib import Path
import numpy as np
import mujoco as mj
from PIL import Image

p = Path(__file__).resolve().parent
m = mj.MjModel.from_xml_path(str(p / "pendulum.xml"))
d = mj.MjData(m)
mj.mj_resetDataKeyframe(m, d, 0)
initial = float(d.qpos[0])
mj.mj_step(m, d, nstep=1000)
assert d.time > 1.99 and np.isfinite(d.qpos).all() and abs(d.qpos[0] - initial) > 0.01
print("MuJoCo", mj.__version__, "steps=1000, simulated seconds=", round(d.time, 3))
with mj.Renderer(m, height=480, width=640) as renderer:
    renderer.update_scene(d)
    rgb = renderer.render()
    assert rgb.std() > 5
    Image.fromarray(rgb).save(p / "pendulum.png")
    from OpenGL import GL

    print("OpenGL", GL.glGetString(GL.GL_RENDERER))
print("PASS: offscreen frame", rgb.shape)
