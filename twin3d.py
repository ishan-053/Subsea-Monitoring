"""Embedded Three.js digital-twin scene (rendered via components.html).

The scene is self-contained HTML.  It receives the current replay state
(leak position / segment / pressures / event times) as JSON and animates
locally, so Streamlit does not need to rebuild it on every replay tick:
app.py only re-renders it when the displayed state bucket changes.

Three.js r149 is bundled locally in assets/three.min.js (MIT licensed,
header preserved in that file) and inlined into the HTML, so the scene
works offline / with CDNs blocked. If it still cannot start (e.g. no
WebGL), a visible fallback message is shown and app.py also offers a
Plotly fallback chart.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

_THREE_JS_PATH = Path(__file__).resolve().parent / "assets" / "three.min.js"


@lru_cache(maxsize=1)
def _three_js_source() -> str:
    """Bundled Three.js r149 source, read once and inlined (no CDN)."""
    try:
        return _THREE_JS_PATH.read_text(encoding="utf-8")
    except OSError:
        return ""  # fallback message below explains; Plotly chart remains


def twin_html(state: dict, height: int = 520) -> str:
    payload = json.dumps(state)
    return f"""
<div id="twin-wrap" style="position:relative;width:100%;height:{height}px;
  background:radial-gradient(ellipse at 50% 30%,#0b3a5c 0%,#062238 55%,#03121f 100%);
  border-radius:14px;overflow:hidden;font-family:Inter,system-ui,sans-serif;">
  <div id="twin-canvas" style="position:absolute;inset:0;"></div>
  <div id="twin-hud" style="position:absolute;top:10px;left:12px;color:#dff4ff;
    font-size:13px;line-height:1.5;text-shadow:0 1px 4px #000;pointer-events:none;"></div>
  <div id="twin-depth" style="position:absolute;right:12px;top:10px;color:#9fd8f5;
    font-size:12px;text-align:right;text-shadow:0 1px 4px #000;pointer-events:none;">
    DEPTH 850 m<br>SEABED -860 m</div>
  <div style="position:absolute;left:12px;bottom:10px;display:flex;gap:6px;">
    <button data-view="overview" class="twin-btn">Overview</button>
    <button data-view="top" class="twin-btn">Top</button>
    <button data-view="leak" class="twin-btn">Leak</button>
  </div>
  <div style="position:absolute;right:12px;bottom:10px;color:#7fb8d8;font-size:11px;">
    drag to orbit &middot; scroll to zoom</div>
  <div id="twin-fallback" style="display:none;position:absolute;inset:0;color:#dff4ff;
    align-items:center;justify-content:center;text-align:center;padding:24px;">
    3D scene could not load (bundled Three.js unavailable or WebGL off).<br>
    Use the Plotly fallback chart below.</div>
  <style>
    .twin-btn{{background:rgba(8,47,73,.85);color:#dff4ff;border:1px solid #1e6f9e;
      border-radius:8px;padding:5px 12px;cursor:pointer;font-size:12px;}}
    .twin-btn:hover{{background:rgba(14,80,120,.95);}}
  </style>
</div>
<script>
{_three_js_source()}
</script>
<script>
(function() {{
  const S = {payload};
  if (typeof THREE === 'undefined') {{
    document.getElementById('twin-fallback').style.display = 'flex';
    return;
  }}
  const wrap = document.getElementById('twin-wrap');
  const holder = document.getElementById('twin-canvas');
  const hud = document.getElementById('twin-hud');
  const W = () => wrap.clientWidth, H = () => wrap.clientHeight;

  const scene = new THREE.Scene();
  scene.fog = new THREE.FogExp2(0x06283f, 0.0065);
  const camera = new THREE.PerspectiveCamera(48, W()/H(), 0.1, 600);
  const renderer = new THREE.WebGLRenderer({{antialias:true, alpha:true}});
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.setSize(W(), H());
  holder.appendChild(renderer.domElement);

  scene.add(new THREE.AmbientLight(0x3d7ca8, 0.9));
  const sun = new THREE.DirectionalLight(0xbfe8ff, 1.15);
  sun.position.set(30, 70, 25); scene.add(sun);
  const fill = new THREE.PointLight(0x1e90c8, 0.7, 220);
  fill.position.set(0, 18, 40); scene.add(fill);

  // Scale: x = metres/100 - 50  (0 m -> -50, 10000 m -> +50)
  const X = m => m/100 - 50;
  const PIPE_Y = -1.2, PIPE_R = 1.15;

  // ---- seabed ----
  const bedGeo = new THREE.PlaneGeometry(190, 90, 90, 40);
  const pos = bedGeo.attributes.position;
  for (let i=0;i<pos.count;i++) {{
    const x=pos.getX(i), y=pos.getY(i);
    pos.setZ(i, Math.sin(x*0.11)*Math.cos(y*0.16)*1.1 + Math.sin(x*0.45+y*0.3)*0.35
      - Math.max(0, 3.2-Math.abs(y))*0.12);
  }}
  bedGeo.computeVertexNormals();
  const bed = new THREE.Mesh(bedGeo, new THREE.MeshStandardMaterial(
    {{color:0x4a5a52, roughness:1, metalness:0}}));
  bed.rotation.x = -Math.PI/2; bed.position.y = PIPE_Y - PIPE_R - 1.15;
  scene.add(bed);
  // rocks
  const rockMat = new THREE.MeshStandardMaterial({{color:0x3c4a4c, roughness:1}});
  for (let i=0;i<70;i++) {{
    const r = 0.25 + Math.random()*1.1;
    const rock = new THREE.Mesh(new THREE.DodecahedronGeometry(r,0), rockMat);
    rock.position.set(-85+Math.random()*170, bed.position.y+r*0.35,
      (Math.random()<0.5?-1:1)*(4+Math.random()*26));
    rock.rotation.set(Math.random()*3,Math.random()*3,Math.random()*3);
    scene.add(rock);
  }}

  // ---- light rays ----
  const rayMat = new THREE.MeshBasicMaterial({{color:0x9fdcff, transparent:true,
    opacity:0.055, side:THREE.DoubleSide, depthWrite:false}});
  for (let i=0;i<7;i++) {{
    const ray = new THREE.Mesh(new THREE.PlaneGeometry(3.5+Math.random()*5, 85), rayMat);
    ray.position.set(-70+i*22+Math.random()*8, 26, -14-Math.random()*16);
    ray.rotation.z = 0.32; scene.add(ray);
  }}

  // ---- marine snow ----
  function makePoints(n, spread, size, color, opacity) {{
    const g = new THREE.BufferGeometry();
    const arr = new Float32Array(n*3);
    for (let i=0;i<n;i++) {{
      arr[i*3]   = (Math.random()-0.5)*spread[0];
      arr[i*3+1] = (Math.random()-0.5)*spread[1];
      arr[i*3+2] = (Math.random()-0.5)*spread[2];
    }}
    g.setAttribute('position', new THREE.BufferAttribute(arr,3));
    const p = new THREE.Points(g, new THREE.PointsMaterial(
      {{color, size, transparent:true, opacity, depthWrite:false}}));
    scene.add(p); return p;
  }}
  const snow = makePoints(850, [190,55,80], 0.14, 0xcfeeff, 0.55);
  snow.position.y = 12;

  // ---- pipeline segments S1..S5 ----
  const segColors = [0x8fa8b5,0x9db4c0,0x8fa8b5,0x9db4c0,0x8fa8b5];
  const segMeshes = [];
  for (let i=0;i<5;i++) {{
    const isLeakSeg = S.segment_code === ('S'+(i+1));
    const mat = new THREE.MeshStandardMaterial({{
      color: isLeakSeg ? 0xb3232a : segColors[i],
      roughness:0.42, metalness:0.72,
      emissive: isLeakSeg ? 0x55060a : 0x0a1c26}});
    const seg = new THREE.Mesh(
      new THREE.CylinderGeometry(PIPE_R, PIPE_R, 20, 36, 1), mat);
    seg.rotation.z = Math.PI/2;
    seg.position.set(X(i*2000+1000), PIPE_Y, 0);
    scene.add(seg); segMeshes.push(seg);
    // concrete weight-coating bands
    for (let b=1;b<5;b++) {{
      const band = new THREE.Mesh(
        new THREE.CylinderGeometry(PIPE_R*1.04, PIPE_R*1.04, 0.5, 36),
        new THREE.MeshStandardMaterial({{color:0x6d7d84, roughness:0.9}}));
      band.rotation.z = Math.PI/2;
      band.position.set(X(i*2000 + b*400), PIPE_Y, 0);
      scene.add(band);
    }}
  }}

  // ---- flanges + valves at segment boundaries ----
  const flangeMat = new THREE.MeshStandardMaterial(
    {{color:0xd7b13c, roughness:0.35, metalness:0.85}});
  for (let i=0;i<=5;i++) {{
    const fx = X(i*2000);
    const flange = new THREE.Mesh(
      new THREE.CylinderGeometry(PIPE_R*1.28, PIPE_R*1.28, 0.55, 36), flangeMat);
    flange.rotation.z = Math.PI/2; flange.position.set(fx, PIPE_Y, 0);
    scene.add(flange);
    if (i>0 && i<5) {{  // isolation valve block
      const valve = new THREE.Mesh(new THREE.BoxGeometry(1.1,1.7,1.1),
        new THREE.MeshStandardMaterial({{color:0xc23b2e, roughness:0.5, metalness:0.4}}));
      valve.position.set(fx, PIPE_Y+PIPE_R+0.8, 0); scene.add(valve);
      const stem = new THREE.Mesh(new THREE.CylinderGeometry(0.16,0.16,1.0,12),
        flangeMat);
      stem.position.set(fx, PIPE_Y+PIPE_R+0.25, 0); scene.add(stem);
    }}
  }}

  // ---- end manifolds + sensor nodes ----
  function manifold(m, label) {{
    const g = new THREE.Group();
    const base = new THREE.Mesh(new THREE.BoxGeometry(4.6,1.0,4.2),
      new THREE.MeshStandardMaterial({{color:0x54656e, roughness:0.8, metalness:0.3}}));
    base.position.y = PIPE_Y-PIPE_R-0.4; g.add(base);
    const block = new THREE.Mesh(new THREE.BoxGeometry(2.6,2.4,2.6),
      new THREE.MeshStandardMaterial({{color:0x2e7ea6, roughness:0.45, metalness:0.6}}));
    block.position.y = PIPE_Y+0.4; g.add(block);
    const riser = new THREE.Mesh(new THREE.CylinderGeometry(0.42,0.42,7,18),
      new THREE.MeshStandardMaterial({{color:0x9db4c0, roughness:0.4, metalness:0.75}}));
    riser.position.set(0, PIPE_Y+4.6, 0); g.add(riser);
    g.position.x = X(m); scene.add(g);
    const sensor = new THREE.Mesh(new THREE.SphereGeometry(0.55,20,20),
      new THREE.MeshBasicMaterial({{color:0x2ee6a8}}));
    sensor.position.set(X(m), PIPE_Y+PIPE_R+1.15, 0); scene.add(sensor);
    return sensor;
  }}
  const inletSensor = manifold(0), outletSensor = manifold(10000);

  // ---- text sprites ----
  function label(text, x, y, color, scale) {{
    const c = document.createElement('canvas'); c.width=512; c.height=128;
    const ctx = c.getContext('2d');
    ctx.font = 'bold 54px Inter, sans-serif'; ctx.textAlign='center';
    ctx.shadowColor='rgba(0,0,0,.85)'; ctx.shadowBlur=10;
    ctx.fillStyle = color || '#dff4ff'; ctx.fillText(text, 256, 78);
    const sp = new THREE.Sprite(new THREE.SpriteMaterial(
      {{map:new THREE.CanvasTexture(c), transparent:true, depthWrite:false}}));
    sp.scale.set(11*(scale||1), 2.75*(scale||1), 1);
    sp.position.set(x,y,0); scene.add(sp); return sp;
  }}
  for (let i=0;i<5;i++)
    label('S'+(i+1)+'  '+(i*2)+'–'+(i*2+2)+' km', X(i*2000+1000), PIPE_Y+4.4,
      S.segment_code===('S'+(i+1)) ? '#ff8a8a' : '#bfe6fa', 0.92);
  label('INLET 0 m', X(0), PIPE_Y+9.6, '#2ee6a8', 0.95);
  label('OUTLET 10,000 m', X(10000), PIPE_Y+9.6, '#2ee6a8', 0.95);

  // ---- flow particles inside pipe ----
  const flow = makePoints(240, [100,0.9,0.9], 0.17, 0x7fe3ff, 0.85);
  flow.position.y = PIPE_Y;

  // ---- leak plume, marker, NPW waves ----
  let plume=null, marker=null, ring=null, waves=[];
  const leakX = (S.leak_m !== null && S.leak_m !== undefined) ? X(S.leak_m) : null;
  if (leakX !== null) {{
    plume = makePoints(340, [1.6,9,1.6], 0.3, 0xeaf7ff, 0.8);
    plume.position.set(leakX, PIPE_Y+PIPE_R+4.2, 0);
    marker = new THREE.Mesh(new THREE.SphereGeometry(0.72,24,24),
      new THREE.MeshBasicMaterial({{color:0xff2e2e}}));
    marker.position.set(leakX, PIPE_Y+PIPE_R*0.55, 0); scene.add(marker);
    ring = new THREE.Mesh(new THREE.TorusGeometry(2.0,0.09,12,48),
      new THREE.MeshBasicMaterial({{color:0xff5252, transparent:true, opacity:0.9}}));
    ring.position.copy(marker.position); ring.rotation.x = Math.PI/2.4;
    scene.add(ring);
    label('⚠ LEAK ' + Math.round(S.leak_m) + ' m', leakX, PIPE_Y+7.6, '#ff6b6b', 1.15);
    const waveMat = new THREE.MeshBasicMaterial({{color:0xffd166, transparent:true,
      opacity:0.85, side:THREE.DoubleSide, depthWrite:false}});
    [-1,1].forEach(dir => {{
      const w = new THREE.Mesh(new THREE.TorusGeometry(PIPE_R*1.45,0.13,10,40), waveMat);
      w.rotation.y = Math.PI/2; w.position.set(leakX, PIPE_Y, 0);
      w.userData.dir = dir; scene.add(w); waves.push(w);
    }});
    const dl = new THREE.PointLight(0xff3333, 1.5, 42);
    dl.position.set(leakX, PIPE_Y+4, 5); scene.add(dl);
  }}

  hud.innerHTML =
    '<b>SUBSEA DIGITAL TWIN</b> &middot; ' + (S.state||'NORMAL') + '<br>' +
    't = ' + Number(S.time_s||0).toFixed(2) + ' s &middot; inlet ' +
      Number(S.inlet_bar||0).toFixed(2) + ' bar &middot; outlet ' +
      Number(S.outlet_bar||0).toFixed(2) + ' bar' +
    (leakX!==null
      ? '<br><span style="color:#ff8a8a">leak ' + Math.round(S.leak_m) + ' m (' +
        S.segment_code + ') &middot; t<sub>in</sub> ' + Number(S.t_in).toFixed(2) +
        ' s &middot; t<sub>out</sub> ' + Number(S.t_out).toFixed(2) + ' s</span>'
      : '<br>no leak localized');

  // ---- camera: orbit drag, zoom, view buttons, idle drift, fly-to ----
  let theta=0.0, phi=1.12, radius=118, target=new THREE.Vector3(0,-0.5,0);
  let goal=null, interacted=false, dragging=false, px=0, py=0;
  const views = {{
    overview: {{theta:0, phi:1.12, radius:118, target:[0,-0.5,0]}},
    top:      {{theta:0, phi:0.18, radius:118, target:[0,-0.5,0]}},
    leak:     leakX!==null
      ? {{theta:0.55, phi:1.05, radius:34, target:[leakX,PIPE_Y+1,0]}}
      : {{theta:0, phi:1.12, radius:118, target:[0,-0.5,0]}}
  }};
  function flyTo(v) {{ goal = {{theta:v.theta, phi:v.phi, radius:v.radius,
    target:new THREE.Vector3(v.target[0],v.target[1],v.target[2])}}; }}
  document.querySelectorAll('.twin-btn').forEach(b =>
    b.addEventListener('click', () => {{ interacted=true; flyTo(views[b.dataset.view]); }}));
  const el = renderer.domElement;
  el.addEventListener('pointerdown', e => {{dragging=true; interacted=true; px=e.clientX; py=e.clientY;}});
  window.addEventListener('pointerup', () => dragging=false);
  window.addEventListener('pointermove', e => {{
    if (!dragging) return;
    theta -= (e.clientX-px)*0.005; phi -= (e.clientY-py)*0.005;
    phi = Math.max(0.12, Math.min(1.5, phi)); px=e.clientX; py=e.clientY; goal=null;
  }});
  el.addEventListener('wheel', e => {{
    e.preventDefault(); interacted=true;
    radius = Math.max(18, Math.min(180, radius + e.deltaY*0.08)); goal=null;
  }}, {{passive:false}});
  if (leakX !== null) flyTo(views.leak);

  const clock = new THREE.Clock();
  function animate() {{
    requestAnimationFrame(animate);
    const dt = Math.min(clock.getDelta(), 0.05), t = clock.elapsedTime;
    if (goal) {{
      const k = 1 - Math.pow(0.02, dt);
      theta += (goal.theta-theta)*k; phi += (goal.phi-phi)*k;
      radius += (goal.radius-radius)*k; target.lerp(goal.target, k);
      if (Math.abs(goal.radius-radius) < 0.15) goal = null;
    }} else if (!interacted && !dragging) {{
      theta = Math.sin(t*0.07)*0.16;
    }}
    camera.position.set(
      target.x + radius*Math.sin(phi)*Math.sin(theta),
      target.y + radius*Math.cos(phi),
      target.z + radius*Math.sin(phi)*Math.cos(theta));
    camera.lookAt(target);

    snow.rotation.y = t*0.004;
    snow.position.y = 12 + Math.sin(t*0.18)*0.8;
    const fp = flow.geometry.attributes.position;
    for (let i=0;i<fp.count;i++) {{
      let x = fp.getX(i) + dt*7.5; if (x>50) x=-50; fp.setX(i,x);
    }}
    fp.needsUpdate = true;
    const blink = 0.65 + 0.55*Math.sin(t*4.2);
    inletSensor.scale.setScalar(blink); outletSensor.scale.setScalar(2-blink);
    if (plume) {{
      const pp = plume.geometry.attributes.position;
      for (let i=0;i<pp.count;i++) {{
        let y = pp.getY(i) + dt*(2.6+ (i%7)*0.35);
        if (y>4.6) y=-4.4;
        pp.setY(i,y); pp.setX(i, pp.getX(i) + Math.sin(t*2+i)*dt*0.22);
      }}
      pp.needsUpdate = true;
      const pulse = 1 + 0.38*Math.sin(t*5.2);
      marker.scale.setScalar(pulse);
      ring.scale.setScalar(1 + 0.55*((t*0.7)%1));
      ring.material.opacity = 0.9*(1-((t*0.7)%1));
      waves.forEach(w => {{
        const endX = w.userData.dir<0 ? X(0) : X(10000);
        const span = Math.abs(endX-leakX);
        const phase = (t*0.22) % 1;
        w.position.x = leakX + w.userData.dir*span*phase;
        w.material.opacity = 0.9*(1-phase*0.75);
      }});
    }}
    renderer.render(scene, camera);
  }}
  animate();
  window.addEventListener('resize', () => {{
    camera.aspect = W()/H(); camera.updateProjectionMatrix();
    renderer.setSize(W(), H());
  }});
}})();
</script>
"""
