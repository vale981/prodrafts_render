import blackboxprotobuf
import struct
import svgwrite
import sqlite3
import plistlib
import os
import re
import json


def to_float(v):
    if not isinstance(v, int):
        return 0.0
    return struct.unpack("f", struct.pack("I", v & 0xFFFFFFFF))[0]


def parse_points(data, point_size=22):
    points = []
    for i in range(0, len(data) - point_size + 1, point_size):
        chunk = data[i : i + point_size]
        try:
            f = struct.unpack("<fff", chunk[:12])
            if not (490000.0 < f[0] < 510000.0 and 490000.0 < f[1] < 510000.0):
                continue
            points.append({"x": f[0], "y": f[1]})
        except:
            continue
    return points


def get_color_and_opacity(ink_data):
    c = ink_data.get("1", {})
    r = int(to_float(c.get("1", 0)) * 255)
    g = int(to_float(c.get("2", 0)) * 255)
    b = int(to_float(c.get("3", 0)) * 255)
    a = to_float(c.get("4", 1.0))
    return f"rgb({r},{g},{b})", a


def get_pins(db_path):
    pins = []
    if not os.path.exists(db_path):
        return pins
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        cursor.execute(
            "SELECT ZNAME, ZCONTENT, ZPOINTVALUE FROM ZDRAFTMARK WHERE ZISDELETE = 0"
        )
        for name, content, point_blob in cursor.fetchall():
            if point_blob:
                plist = plistlib.loads(point_blob)
                coord_str = ""
                for obj in plist.get("$objects", []):
                    if isinstance(obj, str) and obj.startswith("{"):
                        coord_str = obj
                        break
                if coord_str:
                    m = re.match(r"\{([\d\.]+),\s*([\d\.]+)\}", coord_str)
                    if m:
                        x, y = float(m.group(1)), float(m.group(2))
                        pins.append(
                            {"name": name or "Pin", "content": content, "x": x, "y": y}
                        )
        conn.close()
    except Exception as e:
        print(f"Error reading pins: {e}")
    return pins



def render_to_svg_and_html(draw_data_path, db_path, output_dir):
    print(f"Rendering {draw_data_path} to SVG and HTML in {output_dir}...")

    # Ensure output directory exists
    os.makedirs(output_dir, exist_ok=True)

    print("Reading pins from database...")
    pins = get_pins(db_path)
    print(f"Found {len(pins)} pins.")

    print(f"Reading {draw_data_path}...")
    with open(draw_data_path, "rb") as f:
        data = f.read()

    pb_data = data[6:]
    print("Decoding protobuf...")
    try:
        decoded_data, _ = blackboxprotobuf.decode_message(pb_data)
    except Exception as e:
        print(f"Error decoding: {e}")
        return None, None

    inks = decoded_data.get("4", [])
    strokes = decoded_data.get("5", [])
    print(f"Found {len(inks)} inks and {len(strokes)} strokes.")

    parsed_strokes = []
    min_x, min_y = float("inf"), float("inf")
    max_x, max_y = float("-inf"), float("-inf")

    for i, s in enumerate(strokes):
        if "5" in s and "7" in s["5"]:
            pts_data = s["5"]["7"]
            pts = parse_points(pts_data, 22)
            if not pts:
                continue

            ink_idx = s.get("3", {}).get("2", 0)
            if ink_idx < len(inks):
                color, opacity = get_color_and_opacity(inks[ink_idx])
            else:
                color, opacity = "black", 1.0

            parsed_strokes.append({"points": pts, "color": color, "opacity": opacity})
            for p in pts:
                min_x, min_y = min(min_x, p["x"]), min(min_y, p["y"])
                max_x, max_y = max(max_x, p["x"]), max(max_y, p["y"])

    for p in pins:
        min_x, min_y = min(min_x, p["x"]), min(min_y, p["y"])
        max_x, max_y = max(max_x, p["x"]), max(max_y, p["y"])

    if not parsed_strokes and not pins:
        print("Nothing to render.")
        return None, None

    width = max_x - min_x
    height = max_y - min_y

    svg_file_path = os.path.join(output_dir, "drawing.svg")
    html_file_path = os.path.join(output_dir, "index.html")

    dwg = svgwrite.Drawing(svg_file_path, size=(width, height))
    dwg.viewbox(min_x, min_y, width, height)
    dwg.add(dwg.rect(insert=(min_x, min_y), size=(width, height), fill="white"))

    print("Generating strokes...")
    for s in parsed_strokes:
        pts = [(p["x"], p["y"]) for p in s["points"]]
        if len(pts) < 2:
            continue
        dwg.add(
            dwg.polyline(
                pts,
                stroke=s["color"],
                stroke_opacity=s["opacity"],
                fill="none",
                stroke_width=2,
                stroke_linecap="round",
                stroke_linejoin="round",
            )
        )

    print("Generating pins...")
    for p in pins:
        dwg.add(
            dwg.circle(
                center=(p["x"], p["y"]), r=5, fill="red", stroke="black", stroke_width=1
            )
        )
        dwg.add(
            dwg.text(
                p["name"],
                insert=(p["x"] + 7, p["y"] + 4),
                font_size=12,
                fill="red",
                font_family="sans-serif",
            )
        )

    print(f"Saving SVG to {svg_file_path}...")
    dwg.save()

    # Prepare pins for JS
    pins_json = json.dumps(pins)

    # Create HTML with zoom/pan and pin menu
    html_content = f"""<!DOCTYPE html>
<html>
<head>
    <title>PencilKit Render - Pins</title>
    <style>
        body {{ margin: 0; overflow: hidden; background: #eee; font-family: -apple-system, sans-serif; display: flex; }}
        #sidebar {{
            width: 250px;
            height: 100vh;
            background: white;
            border-right: 1px solid #ccc;
            overflow-y: auto;
            z-index: 100;
            box-shadow: 2px 0 5px rgba(0,0,0,0.1);
            flex-shrink: 0;
        }}
        #sidebar h2 {{ padding: 15px; margin: 0; background: #f8f8f8; font-size: 1.2rem; border-bottom: 1px solid #eee; }}
        .pin-item {{
            padding: 12px 15px;
            cursor: pointer;
            border-bottom: 1px solid #eee;
            transition: background 0.2s;
        }}
        .pin-item:hover {{ background: #f0f7ff; }}
        .pin-item .name {{ font-weight: bold; display: block; }}
        .pin-item .coords {{ font-size: 0.8rem; color: #666; }}
        
        #container {{ flex: 1; height: 100vh; cursor: grab; position: relative; overflow: hidden; background: #eee; }}
        #container:active {{ cursor: grabbing; }}
        #viewport {{ transform-origin: 0 0; position: absolute; }}
        svg {{ background: white; box-shadow: 0 0 20px rgba(0,0,0,0.2); }}
        
        #controls {{ position: fixed; bottom: 20px; right: 20px; background: rgba(255,255,255,0.9); padding: 10px; border-radius: 8px; font-size: 0.9rem; border: 1px solid #ccc; pointer-events: none; }}
        button {{
            width: 100%; padding: 10px; margin-top: 10px; cursor: pointer;
            background: #007aff; color: white; border: none; border-radius: 5px;
        }}
        button:hover {{ background: #0056b3; }}
    </style>
</head>
<body>
    <div id="sidebar">
        <h2>Pins</h2>
        <div id="pin-list"></div>
        <div style="padding: 15px;">
            <button onclick="resetView()">Reset View</button>
        </div>
    </div>
    <div id="container">
        <div id="viewport">{dwg.tostring()}</div>
    </div>
    <div id="controls">
        Scroll: Zoom | Drag: Pan
    </div>

    <script>
        const pins = {pins_json};
        const minX = {min_x};
        const minY = {min_y};
        
        const container = document.getElementById('container');
        const viewport = document.getElementById('viewport');
        const pinList = document.getElementById('pin-list');
        const svg = document.querySelector('svg');

        let scale = 1, pointX = 0, pointY = 0, startX = 0, startY = 0, isPanning = false;

        function setTransform(animate = false) {{
            if (animate) viewport.style.transition = 'transform 0.3s ease-out';
            else viewport.style.transition = 'none';
            viewport.style.transform = `translate(${{pointX}}px, ${{pointY}}px) scale(${{scale}})`;
        }}

        function centerOn(x, y, zoom = 2) {{
            scale = zoom;
            pointX = container.offsetWidth / 2 - (x - minX) * scale;
            pointY = container.offsetHeight / 2 - (y - minY) * scale;
            setTransform(true);
        }}

        function resetView() {{
            const svgW = parseFloat(svg.getAttribute('width'));
            const svgH = parseFloat(svg.getAttribute('height'));
            scale = Math.min(container.offsetWidth / svgW, container.offsetHeight / svgH) * 0.9;
            pointX = (container.offsetWidth - svgW * scale) / 2;
            pointY = (container.offsetHeight - svgH * scale) / 2;
            setTransform(true);
        }}

        // Populate pin list
        pins.forEach(p => {{
            const div = document.createElement('div');
            div.className = 'pin-item';
            div.innerHTML = `<span class="name">${{p.name}}</span><span class="coords">${{p.x.toFixed(1)}}, ${{p.y.toFixed(1)}}</span>`;
            div.onclick = () => centerOn(p.x, p.y);
            pinList.appendChild(div);
        }});

        container.onmousedown = function(e) {{
            if (e.button !== 0) return;
            isPanning = true;
            startX = e.clientX - pointX;
            startY = e.clientY - pointY;
        }};

        window.onmouseup = () => isPanning = false;
        window.onmousemove = function(e) {{
            if (!isPanning) return;
            pointX = e.clientX - startX;
            pointY = e.clientY - startY;
            setTransform();
        }};

        container.onwheel = function(e) {{
            e.preventDefault();
            const rect = container.getBoundingClientRect();
            const mouseX = e.clientX - rect.left;
            const mouseY = e.clientY - rect.top;
            
            const xs = (mouseX - pointX) / scale;
            const ys = (mouseY - pointY) / scale;
            const delta = -e.deltaY;
            
            const factor = delta > 0 ? 1.2 : 1/1.2;
            scale *= factor;
            
            pointX = mouseX - xs * scale;
            pointY = mouseY - ys * scale;
            setTransform();
        }};

        window.onload = resetView;
        window.onresize = resetView;
    </script>
</body>
</html>
"""
    with open(html_file_path, "w") as f:
        f.write(html_content)

    print(f"Done! Created {svg_file_path} and {html_file_path} (with pin menu).")
    return svg_file_path, html_file_path


if __name__ == "__main__":
    # Example usage if run directly
    current_dir = os.path.dirname(os.path.abspath(__file__))
    draw_data_path = os.path.join(current_dir, "draw.data")
    db_path = os.path.join(current_dir, "draft.database.sqlite")
    output_dir = os.path.join(current_dir, "output")
    
    # Create dummy files for testing if they don't exist
    if not os.path.exists(draw_data_path):
        with open(draw_data_path, 'wb') as f:
            f.write(b'wrd\x00\x00\x00\x00' + b'\x00'*100) # Minimal dummy data
    if not os.path.exists(db_path):
        import sqlite3
        conn = sqlite3.connect(db_path)
        conn.close()

    svg_path, html_path = render_to_svg_and_html(draw_data_path, db_path, output_dir)
    if svg_path:
        print(f"Generated SVG: {svg_path}")
        print(f"Generated HTML: {html_path}")
