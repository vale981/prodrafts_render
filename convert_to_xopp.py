import blackboxprotobuf
import struct
import gzip
import xml.etree.ElementTree as ET
import sys
import os
import sqlite3
import plistlib
import re

def to_float(v):
    if not isinstance(v, int): return 0.0
    return struct.unpack('f', struct.pack('I', v & 0xFFFFFFFF))[0]

def parse_points(data, point_size=22):
    points = []
    for i in range(0, len(data) - point_size + 1, point_size):
        chunk = data[i:i+point_size]
        try:
            f = struct.unpack('<fff', chunk[:12])
            force_raw = struct.unpack('<H', chunk[16:18])[0]
            force = force_raw / 1000.0
            
            if not (490000.0 < f[0] < 510000.0 and 490000.0 < f[1] < 510000.0):
                continue
            points.append({'x': f[0], 'y': f[1], 'force': force})
        except:
            continue
    return points

def get_color_hex(ink_data):
    c = ink_data.get('1', {})
    r = int(to_float(c.get('1', 0)) * 255)
    g = int(to_float(c.get('2', 0)) * 255)
    b = int(to_float(c.get('3', 0)) * 255)
    a = int(to_float(c.get('4', 1.0)) * 255)
    return f"#{r:02x}{g:02x}{b:02x}{a:02x}"

def get_pins(db_path):
    pins = []
    if not os.path.exists(db_path):
        return pins
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        cursor.execute("SELECT ZNAME, ZCONTENT, ZPOINTVALUE FROM ZDRAFTMARK WHERE ZISDELETE = 0")
        for name, content, point_blob in cursor.fetchall():
            if point_blob:
                plist = plistlib.loads(point_blob)
                coord_str = ""
                for obj in plist.get('$objects', []):
                    if isinstance(obj, str) and obj.startswith('{'):
                        coord_str = obj
                        break
                if coord_str:
                    m = re.match(r'\{([\d\.]+),\s*([\d\.]+)\}', coord_str)
                    if m:
                        x, y = float(m.group(1)), float(m.group(2))
                        pins.append({'name': name or "Pin", 'content': content, 'x': x, 'y': y})
        conn.close()
    except Exception as e:
        print(f"Error reading pins: {e}")
    return pins

def main():
    db_path = 'draft.database.sqlite'
    pins = get_pins(db_path)
    print(f"Found {len(pins)} pins.")

    if not os.path.exists('draw.data'):
        print("Error: draw.data not found.")
        return

    print("Reading draw.data...")
    with open('draw.data', 'rb') as f:
        data = f.read()

    pb_data = data[6:]
    print("Decoding protobuf...")
    try:
        decoded_data, _ = blackboxprotobuf.decode_message(pb_data)
    except Exception as e:
        print(f"Error: {e}")
        return

    inks = decoded_data.get('4', [])
    strokes = decoded_data.get('5', [])
    print(f"Found {len(inks)} inks and {len(strokes)} strokes.")

    parsed_strokes = []
    min_x, min_y = float('inf'), float('inf')
    max_x, max_y = float('-inf'), float('-inf')

    for i, s in enumerate(strokes):
        if "5" in s and "7" in s["5"]:
            pts_data = s["5"]["7"]
            pts = parse_points(pts_data, 22)
            if not pts: continue
            
            ink_idx = s.get('3', {}).get('2', 0)
            color = get_color_hex(inks[ink_idx]) if ink_idx < len(inks) else "#000000ff"
            
            parsed_strokes.append({'points': pts, 'color': color})
            for p in pts:
                min_x, min_y = min(min_x, p['x']), min(min_y, p['y'])
                max_x, max_y = max(max_x, p['x']), max(max_y, p['y'])

    for p in pins:
        min_x, min_y = min(min_x, p['x']), min(min_y, p['y'])
        max_x, max_y = max(max_x, p['x']), max(max_y, p['y'])

    if not parsed_strokes and not pins:
        print("No data parsed.")
        return

    width = max_x - min_x
    height = max_y - min_y
    padding = 20
    target_width = width + 2 * padding
    target_height = height + 2 * padding

    print(f"Generating Xopp (size {target_width:.1f} x {target_height:.1f})...")
    
    xournal = ET.Element('xournal', version="1.1.0")
    page = ET.SubElement(xournal, 'page', width=str(target_width), height=str(target_height))
    ET.SubElement(page, 'background', type="solid", color="#ffffffff", style="none")
    layer = ET.SubElement(page, 'layer')

    for s in parsed_strokes:
        coords = []
        widths = []
        base_width = 1.5
        for p in s['points']:
            rel_x = p['x'] - min_x + padding
            rel_y = p['y'] - min_y + padding
            coords.append(f"{rel_x:.2f} {rel_y:.2f}")
            widths.append(f"{max(0.1, p['force'] * base_width):.2f}")
        
        width_str = f"{base_width} " + " ".join(widths)
        stroke = ET.SubElement(layer, 'stroke', tool="pen", color=s['color'], width=width_str, capStyle="round")
        stroke.text = " ".join(coords)

    for p in pins:
        rel_x = p['x'] - min_x + padding
        rel_y = p['y'] - min_y + padding
        # Xopp text element
        text = ET.SubElement(layer, 'text', 
                                x=str(rel_x + 5), 
                                y=str(rel_y), 
                                size="12", 
                                font="Sans", 
                                color="#ff0000ff")
        text.text = p['name']
        # Add a small stroke to represent the pin dot
        dot = ET.SubElement(layer, 'stroke', tool="pen", color="#ff0000ff", width="3.0", capStyle="round")
        dot.text = f"{rel_x:.2f} {rel_y:.2f} {rel_x+0.1:.2f} {rel_y+0.1:.2f}"

    xml_str = ET.tostring(xournal, encoding='UTF-8', xml_declaration=True)
    with gzip.open('drawing.xopp', 'wb') as f:
        f.write(xml_str)
    print("Done! drawing.xopp created with pins.")

if __name__ == "__main__":
    main()

if __name__ == "__main__":
    main()
