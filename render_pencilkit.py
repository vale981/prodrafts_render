import blackboxprotobuf
import struct
import svgwrite
import sqlite3
import plistlib
import os
import re
import json
import math
import gzip
import xml.etree.ElementTree as ET

def to_float(v):
    if isinstance(v, float): return v
    if not isinstance(v, int): return 0.0
    return struct.unpack("f", struct.pack("I", v & 0xFFFFFFFF))[0]

def to_double(v):
    if not isinstance(v, int): return 0.0
    try:
        return struct.unpack("d", struct.pack("Q", v & 0xFFFFFFFFFFFFFFFF))[0]
    except: return 0.0

INK_FALLBACKS = {
    "com.apple.ink.pen": 2.5,
    "com.apple.ink.fountainpen": 3.0,
    "com.apple.ink.marker": 20.0,
    "com.apple.ink.pencil": 1.5,
    "com.apple.ink.crayon": 15.0,
    "com.apple.ink.reedcalligraphy": 15.0
}

def parse_points_with_size(data, point_size, expected_count=None):
    points = []
    header_size = 0
    if expected_count is not None:
        if len(data) < expected_count * point_size: return None
        header_size = len(data) - (expected_count * point_size)
    elif len(data) % point_size != 0: return None

    for i in range(header_size, len(data), point_size):
        chunk = data[i : i + point_size]
        if len(chunk) < 8: continue
        try:
            f = struct.unpack("<ff", chunk[:8])
            x, y = f[0], f[1]
            if not (math.isfinite(x) and math.isfinite(y)): continue
            if not (-10000000 < x < 10000000 and -10000000 < y < 10000000): continue
            if abs(x) < 0.1 and abs(y) < 0.1: continue

            time = 0.0
            if len(chunk) >= 12:
                t_val = struct.unpack("<f", chunk[8:12])[0]
                if math.isfinite(t_val) and 0 <= t_val < 10000: time = t_val
            
            points.append({"x": x, "y": y, "time": time})
        except: continue
    return points

def get_best_points(blob, expected_count=None):
    if not blob or not isinstance(blob, bytes): return []
    if expected_count and expected_count > 0:
        ratio = len(blob) / expected_count
        if ratio >= 8 and len(blob) % expected_count == 0:
            pts = parse_points_with_size(blob, int(ratio), expected_count)
            if pts: return pts
        for size in [26, 24, 22, 20, 18, 16, 14, 12, 8]:
            if abs(ratio - size) < 0.01:
                pts = parse_points_with_size(blob, size, expected_count)
                if pts: return pts
        for h in [24, 32, 48, 8, 16]:
            if len(blob) > h:
                rem = len(blob) - h
                if rem % expected_count == 0:
                    size = rem // expected_count
                    if size >= 8:
                        pts = parse_points_with_size(blob, size, expected_count)
                        if pts: return pts
    for size in [26, 24, 22, 20, 18, 16, 14, 12, 8, 28, 32]:
        if len(blob) % size == 0:
            pts = parse_points_with_size(blob, size)
            if pts and len(pts) > 0: return pts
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
    if not isinstance(ink_data, dict): return "rgb(0,0,0)", 1.0
    try:
        c = ink_data.get("1") or ink_data.get(1)
        if not isinstance(c, dict): return "rgb(0,0,0)", 1.0
        def get_f(d, key):
            v = d.get(str(key)) if str(key) in d else d.get(int(key), 0)
            return to_float(v)
        r, g, b = int(get_f(c, 1) * 255), int(get_f(c, 2) * 255), int(get_f(c, 3) * 255)
        a = get_f(c, 4)
        if a == 0 and r == 0 and g == 0 and b == 0: a = 1.0
        return f"rgb({r},{g},{b})", a
    except: return "rgb(0,0,0)", 1.0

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

    all_valid_strokes = []
    min_x, min_y, max_x, max_y = float("inf"), float("inf"), float("-inf"), float("-inf")
    
    for s in strokes_raw:
        try:
            s_msg = s.get('5', {})
            if isinstance(s_msg, dict): s_msg = [s_msg]
            all_pts = []
            for sub in s_msg:
                blob, count = sub.get('7'), sub.get('3')
                if blob: all_pts.extend(get_best_points(blob, expected_count=count))
            if not all_pts: continue
            all_pts.sort(key=lambda x: x["time"])
            valid_pts = [all_pts[0]]
            for i in range(1, len(all_pts)):
                if math.hypot(all_pts[i-1]['x'] - all_pts[i]['x'], all_pts[i-1]['y'] - all_pts[i]['y']) < 10000:
                    valid_pts.append(all_pts[i])
            if not valid_pts: continue
            s3 = s.get('3', {})
            if isinstance(s3, list): s3 = s3[0]
            ink_idx = s3.get('2', 0)
            ink_data = inks_raw[ink_idx] if ink_idx < len(inks_raw) else {}
            
            # Apply transformation if present (Field 7 or Field 15 often contain the matrix)
            transform = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
            for fid in ['7', '15', 7, 15]:
                f_val = s.get(fid)
                if isinstance(f_val, dict) and len(f_val) == 6:
                    try:
                        mat = [to_float(f_val.get(str(k), f_val.get(k, 0))) for k in range(1, 7)]
                        if any(abs(v) > 0.0001 for v in mat[:4]): # Check if it's a valid matrix (not all zeros)
                            transform = mat
                            break
                    except: pass
            
            a, b, c, d, tx, ty = transform
            # Calculate scale factor (magnitude of the transformed unit vector)
            scale_factor = math.sqrt(a*a + b*b)
            
            for p in valid_pts:
                ox, oy = p['x'], p['y']
                p['x'] = a * ox + c * oy + tx
                p['y'] = b * ox + d * oy + ty

            color, opacity = get_ink_color(ink_data)
            ink_type = ink_data.get('2', 'com.apple.ink.pen')
            stroke_width = INK_FALLBACKS.get(ink_type, 2.5) * scale_factor
            if stroke_width > 200: stroke_width = 200

            all_valid_strokes.append({
                "points": valid_pts,
                "color": color,
                "opacity": opacity,
                "width": stroke_width
            })
            for p in valid_pts:
                min_x, min_y, max_x, max_y = min(min_x, p["x"]), min(min_y, p["y"]), max(max_x, p["x"]), max(max_y, p["y"])
        except: continue

    for p in pins: min_x, min_y, max_x, max_y = min(min_x, p["x"]), min(min_y, p["y"]), max(max_x, p["x"]), max(max_y, p["y"])

    if not all_valid_strokes and not pins: return None, None
    margin = 20
    min_x, min_y, max_x, max_y = min_x - margin, min_y - margin, max_x + margin, max_y + margin
    width, height = max_x - min_x, max_y - min_y

    svg_path, html_path, xopp_path = os.path.join(output_dir, "drawing.svg"), os.path.join(output_dir, "index.html"), os.path.join(output_dir, "drawing.xopp")
    
    # Render SVG
    dwg = svgwrite.Drawing(svg_path, size=(width, height))
    dwg.viewbox(min_x, min_y, width, height)
    dwg.add(dwg.rect(insert=(min_x, min_y), size=(width, height), fill="white"))
    for s in all_valid_strokes:
        path_str = get_bezier_path(s["points"])
        if path_str:
            dwg.add(dwg.path(d=path_str, stroke=s["color"], stroke_opacity=s["opacity"], fill="none", stroke_width=s["width"], stroke_linecap="round", stroke_linejoin="round"))
    for p in pins:
        dwg.add(dwg.circle(center=(p["x"], p["y"]), r=5, fill="red", stroke="black", stroke_width=1))
        dwg.add(dwg.text(p["name"], insert=(p["x"]+7, p["y"]+4), font_size=12, fill="red", font_family="sans-serif"))
    dwg.save(pretty=True)

    # Render XOPP
    xournal = ET.Element('xournal', version="1.1.0")
    page = ET.SubElement(xournal, 'page', width=str(width), height=str(height))
    ET.SubElement(page, 'background', type="solid", color="#ffffffff", style="none")
    layer = ET.SubElement(page, 'layer')
    for s in all_valid_strokes:
        coords = [f"{p['x'] - min_x:.2f} {p['y'] - min_y:.2f}" for p in s["points"]]
        # Map colors to #rrggbbaa for XOPP
        colors = re.findall(r"\d+", s["color"])
        stroke_color = "#000000ff"
        if len(colors) >= 3:
            r, g, b = map(int, colors)
            alpha = int(s["opacity"] * 255)
            stroke_color = f"#{r:02x}{g:02x}{b:02x}{alpha:02x}"
        stroke = ET.SubElement(layer, 'stroke', tool="pen", color=stroke_color, width=f"{s['width']:.2f}", capStyle="round")
        stroke.text = " ".join(coords)
    for p in pins:
        text = ET.SubElement(layer, 'text', x=str(p['x'] - min_x + 5), y=str(p['y'] - min_y), size="12", font="Sans", color="#ff0000ff")
        text.text = p['name']
        dot = ET.SubElement(layer, 'stroke', tool="pen", color="#ff0000ff", width="3.0", capStyle="round")
        dot.text = f"{p['x']-min_x:.2f} {p['y']-min_y:.2f} {p['x']-min_x+0.1:.2f} {p['y']-min_y+0.1:.2f}"
    with gzip.open(xopp_path, 'wb') as f_xopp: f_xopp.write(ET.tostring(xournal, encoding='UTF-8', xml_declaration=True))

    html_content = f"""<!DOCTYPE html><html><head><title>PencilKit Render</title><style>
        body {{ margin: 0; overflow: hidden; background: #eee; font-family: -apple-system, sans-serif; display: flex; }}
        #sidebar {{ width: 250px; height: 100vh; background: white; border-right: 1px solid #ccc; overflow-y: auto; flex-shrink: 0; box-shadow: 2px 0 5px rgba(0,0,0,0.1); z-index: 10; display: flex; flex-direction: column; }}
        #sidebar h2 {{ padding: 15px; margin: 0; background: #f8f8f8; border-bottom: 1px solid #eee; }}
        #pin-list {{ flex: 1; overflow-y: auto; }}
        .pin-item {{ padding: 12px 15px; cursor: pointer; border-bottom: 1px solid #eee; transition: background 0.2s; }}
        .pin-item:hover {{ background: #f0f7ff; }}
        #container {{ flex: 1; height: 100vh; cursor: grab; position: relative; overflow: hidden; background: #ddd; }}
        #container:active {{ cursor: grabbing; }}
        #viewport {{ transform-origin: 0 0; position: absolute; }}
        svg {{ background: white; box-shadow: 0 0 20px rgba(0,0,0,0.2); }}
        #controls {{ position: fixed; bottom: 20px; right: 20px; background: rgba(255,255,255,0.8); padding: 10px; border-radius: 8px; font-size: 0.8rem; border: 1px solid #ccc; pointer-events: none; }}
        .btn {{ margin: 10px 15px; padding: 10px; background: #007aff; color: white; border: none; border-radius: 6px; cursor: pointer; font-weight: 500; text-align: center; text-decoration: none; display: block; }}
        .btn:hover {{ background: #0056b3; }}
        .btn-secondary {{ background: #34c759; }}
        .btn-secondary:hover {{ background: #28a745; }}
    </style></head><body><div id="sidebar"><h2>Pins</h2><div id="pin-list"></div>
    <a href="drawing.xopp" class="btn btn-secondary" download>Download .xopp</a>
    <button class="btn" onclick="resetView(true)">Reset View</button></div>
    <div id="container"><div id="viewport">{dwg.tostring()}</div></div><div id="controls">Scroll to Zoom | Drag to Pan</div>
    <script>
        const pins = {json.dumps(pins)}, minX = {min_x}, minY = {min_y};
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
            e.preventDefault(); const factor = e.deltaY < 0 ? 1.1 : 1 / 1.1;
            const rect = container.getBoundingClientRect();
            const mouseX = e.clientX - rect.left, mouseY = e.clientY - rect.top;
            const xs = (mouseX - pointX) / scale, ys = (mouseY - pointY) / scale;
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
