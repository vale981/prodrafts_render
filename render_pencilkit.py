import blackboxprotobuf
import struct
import svgwrite
import sqlite3
import plistlib
import os
import re
import json
import math

def to_float(v):
    if isinstance(v, float): return v
    if not isinstance(v, int): return 0.0
    return struct.unpack("f", struct.pack("I", v & 0xFFFFFFFF))[0]

def parse_points_with_size(data, point_size):
    points = []
    # If the blob length isn't a multiple, it's likely the wrong size
    if len(data) % point_size != 0:
        return None
    for i in range(0, len(data), point_size):
        chunk = data[i : i + point_size]
        try:
            f = struct.unpack("<ffff", chunk[:16])
            if not all(math.isfinite(x) for x in f): continue
            # PencilKit drawings are typically in the [400k, 600k] range
            if not (400000 < f[0] < 600000 and 400000 < f[1] < 600000): continue
            if f[3] <= 0 or f[3] > 100: continue # Sanity check for radius
            points.append({"x": f[0], "y": f[1], "time": f[2], "radius": f[3]})
        except: continue
    return points

def get_best_points(blob):
    if not blob or not isinstance(blob, bytes): return []
    # Test common record sizes, prioritize those that divide the length perfectly
    for size in [24, 22, 20, 28, 32]:
        pts = parse_points_with_size(blob, size)
        if pts and len(pts) > 0:
            return pts
    return []

def get_bezier_path(points):
    if len(points) == 0: return ""
    path_data = [f"M {points[0]['x']},{points[0]['y']}"]
    if len(points) == 1:
        path_data.append(f"L {points[0]['x'] + 0.1},{points[0]['y'] + 0.1}")
        return " ".join(path_data)
    if len(points) == 2:
        path_data.append(f"L {points[1]['x']},{points[1]['y']}")
        return " ".join(path_data)
    mid0_x, mid0_y = (points[0]['x'] + points[1]['x']) / 2, (points[0]['y'] + points[1]['y']) / 2
    path_data.append(f"L {mid0_x},{mid0_y}")
    for i in range(1, len(points) - 1):
        p_curr, p_next = points[i], points[i+1]
        mid_x, mid_y = (p_curr['x'] + p_next['x']) / 2, (p_curr['y'] + p_next['y']) / 2
        path_data.append(f"Q {p_curr['x']},{p_curr['y']} {mid_x},{mid_y}")
    path_data.append(f"L {points[-1]['x']},{points[-1]['y']}")
    return " ".join(path_data)

def get_ink_color(ink_data):
    try:
        # Support both string and int keys for robustness
        c = ink_data.get("1") or ink_data.get(1) or {}
        r_val = c.get("1") if "1" in c else c.get(1, 0)
        g_val = c.get("2") if "2" in c else c.get(2, 0)
        b_val = c.get("3") if "3" in c else c.get(3, 0)
        a_val = c.get("4") if "4" in c else c.get(4, 1065353216) # default 1.0
        
        r, g, b = int(to_float(r_val)*255), int(to_float(g_val)*255), int(to_float(b_val)*255)
        a = to_float(a_val)
        return f"rgb({r},{g},{b})", a
    except: return "black", 1.0

def get_pins(db_path):
    pins = []
    if not os.path.exists(db_path): return pins
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        cursor.execute("SELECT ZNAME, ZCONTENT, ZPOINTVALUE FROM ZDRAFTMARK WHERE ZISDELETE = 0")
        for name, content, point_blob in cursor.fetchall():
            if point_blob:
                plist = plistlib.loads(point_blob)
                coord_str = next((obj for obj in plist.get("$objects", []) if isinstance(obj, str) and obj.startswith("{")), "")
                m = re.match(r"\{([\d\.]+),\s*([\d\.]+)\}", coord_str)
                if m: pins.append({"name": name or "Pin", "content": content, "x": float(m.group(1)), "y": float(m.group(2))})
        conn.close()
    except Exception as e: print(f"Error reading pins: {e}")
    return pins

def render_to_svg_and_html(draw_data_path, db_path, output_dir):
    print(f"Rendering {draw_data_path}...")
    os.makedirs(output_dir, exist_ok=True)
    pins = get_pins(db_path)
    with open(draw_data_path, "rb") as f: data = f.read()
    try: decoded, _ = blackboxprotobuf.decode_message(data[6:])
    except: return None, None

    inks_raw = decoded.get('4', [])
    if isinstance(inks_raw, dict): inks_raw = [inks_raw]
    
    strokes_raw = decoded.get('5', [])
    if isinstance(strokes_raw, dict): strokes_raw = [strokes_raw]

    parsed_strokes = []
    min_x, min_y, max_x, max_y = float("inf"), float("inf"), float("-inf"), float("-inf")

    for s in strokes_raw:
        try:
            s_msg = s.get('5', {})
            if isinstance(s_msg, dict): s_msg = [s_msg]
            all_pts = []
            for sub in s_msg:
                blob = sub.get('7')
                if blob: all_pts.extend(get_best_points(blob))
            
            if not all_pts: continue
            all_pts.sort(key=lambda x: x["time"])
            
            # Distance jump filter
            valid_pts = [all_pts[0]]
            for i in range(1, len(all_pts)):
                if math.hypot(all_pts[i-1]['x'] - all_pts[i]['x'], all_pts[i-1]['y'] - all_pts[i]['y']) < 2000:
                    valid_pts.append(all_pts[i])
            
            if not valid_pts: continue

            s3 = s.get('3', {})
            if isinstance(s3, list): s3 = s3[0]
            ink_idx = s3.get('2', 0)

            color, opacity = get_ink_color(inks_raw[ink_idx]) if ink_idx < len(inks_raw) else ("black", 1.0)
            avg_radius = sum(p["radius"] for p in valid_pts) / len(valid_pts)
            
            parsed_strokes.append({"points": valid_pts, "color": color, "opacity": opacity, "width": avg_radius * 1.5})
            for p in valid_pts:
                min_x, min_y = min(min_x, p["x"]), min(min_y, p["y"])
                max_x, max_y = max(max_x, p["x"]), max(max_y, p["y"])
        except: continue

    for p in pins:
        min_x, min_y = min(min_x, p["x"]), min(min_y, p["y"])
        max_x, max_y = max(max_x, p["x"]), max(max_y, p["y"])

    if not parsed_strokes and not pins: return None, None

    width, height = max_x - min_x, max_y - min_y
    svg_path, html_path = os.path.join(output_dir, "drawing.svg"), os.path.join(output_dir, "index.html")
    dwg = svgwrite.Drawing(svg_path, size=(width, height))
    dwg.viewbox(min_x, min_y, width, height)
    dwg.add(dwg.rect(insert=(min_x, min_y), size=(width, height), fill="white"))

    for s in parsed_strokes:
        path_str = get_bezier_path(s["points"])
        if path_str: dwg.add(dwg.path(d=path_str, stroke=s["color"], stroke_opacity=s["opacity"], fill="none", stroke_width=s["width"], stroke_linecap="round", stroke_linejoin="round"))

    for p in pins:
        dwg.add(dwg.circle(center=(p["x"], p["y"]), r=5, fill="red", stroke="black", stroke_width=1))
        dwg.add(dwg.text(p["name"], insert=(p["x"]+7, p["y"]+4), font_size=12, fill="red", font_family="sans-serif"))
    dwg.save()

    pins_json = json.dumps(pins)
    html_content = f"""<!DOCTYPE html><html><head><title>PencilKit Render</title><style>
        body {{ margin: 0; overflow: hidden; background: #eee; font-family: -apple-system, sans-serif; display: flex; }}
        #sidebar {{ width: 250px; height: 100vh; background: white; border-right: 1px solid #ccc; overflow-y: auto; flex-shrink: 0; box-shadow: 2px 0 5px rgba(0,0,0,0.1); z-index: 10; }}
        #sidebar h2 {{ padding: 15px; margin: 0; background: #f8f8f8; border-bottom: 1px solid #eee; }}
        .pin-item {{ padding: 12px 15px; cursor: pointer; border-bottom: 1px solid #eee; transition: background 0.2s; }}
        .pin-item:hover {{ background: #f0f7ff; }}
        #container {{ flex: 1; height: 100vh; cursor: grab; position: relative; overflow: hidden; background: #ddd; }}
        #container:active {{ cursor: grabbing; }}
        #viewport {{ transform-origin: 0 0; position: absolute; }}
        svg {{ background: white; box-shadow: 0 0 20px rgba(0,0,0,0.2); }}
        #controls {{ position: fixed; bottom: 20px; right: 20px; background: rgba(255,255,255,0.8); padding: 10px; border-radius: 8px; font-size: 0.8rem; border: 1px solid #ccc; pointer-events: none; }}
        .btn {{ width: calc(100% - 30px); margin: 15px; padding: 10px; background: #007aff; color: white; border: none; border-radius: 6px; cursor: pointer; font-weight: 500; }}
        .btn:hover {{ background: #0056b3; }}
    </style></head><body><div id="sidebar"><h2>Pins</h2><div id="pin-list"></div><button class="btn" onclick="resetView(true)">Reset View</button></div>
    <div id="container"><div id="viewport">{dwg.tostring()}</div></div><div id="controls">Scroll to Zoom | Drag to Pan</div>
    <script>
        const pins = {pins_json}, minX = {min_x}, minY = {min_y};
        const viewport = document.getElementById('viewport'), container = document.getElementById('container'), svg = document.querySelector('svg');
        let scale = 1, pointX = 0, pointY = 0, isPanning = false, startX, startY;
        function setTransform(animate = false) {{ viewport.style.transition = animate ? 'transform 0.3s ease-out' : 'none'; viewport.style.transform = `translate(${{pointX}}px, ${{pointY}}px) scale(${{scale}})`; }}
        function resetView(animate = false) {{
            const sw = parseFloat(svg.getAttribute('width')), sh = parseFloat(svg.getAttribute('height'));
            if (!sw || !sh) return;
            scale = Math.min(container.offsetWidth / sw, container.offsetHeight / sh) * 0.9;
            pointX = (container.offsetWidth - sw * scale) / 2; pointY = (container.offsetHeight - sh * scale) / 2;
            setTransform(animate);
        }}
        function centerOn(x, y) {{ scale = 2; pointX = container.offsetWidth/2 - (x-minX)*scale; pointY = container.offsetHeight/2 - (y-minY)*scale; setTransform(true); }}
        pins.forEach(p => {{
            const d = document.createElement('div'); d.className = 'pin-item';
            d.innerHTML = `<strong>${{p.name || 'Pin'}}</strong><br><small>${{p.x.toFixed(1)}}, ${{p.y.toFixed(1)}}</small>`;
            d.onclick = () => centerOn(p.x, p.y); document.getElementById('pin-list').appendChild(d);
        }});
        container.addEventListener('mousedown', e => {{ if(e.button !== 0) return; isPanning = true; startX = e.clientX - pointX; startY = e.clientY - pointY; viewport.style.transition = 'none'; }});
        window.addEventListener('mousemove', e => {{ if(!isPanning) return; pointX = e.clientX - startX; pointY = e.clientY - startY; setTransform(); }});
        window.addEventListener('mouseup', () => isPanning = false);
        container.addEventListener('wheel', e => {{
            e.preventDefault(); const rect = container.getBoundingClientRect();
            const mouseX = e.clientX - rect.left, mouseY = e.clientY - rect.top;
            const xs = (mouseX - pointX) / scale, ys = (mouseY - pointY) / scale;
            const factor = e.deltaY < 0 ? 1.1 : 1 / 1.1;
            scale = Math.min(Math.max(scale * factor, 0.01), 50);
            pointX = mouseX - xs * scale; pointY = mouseY - ys * scale; setTransform();
        }}, {{ passive: false }});
        window.addEventListener('resize', () => resetView());
        window.onload = () => resetView();
        if (document.readyState === 'complete') resetView();
    </script></body></html>"""
    with open(html_path, "w") as f: f.write(html_content)
    return svg_path, html_path

if __name__ == "__main__": pass
