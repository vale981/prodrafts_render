import os
import sys
import shutil
import json
from pyicloud import PyiCloudService
from pyicloud.exceptions import PyiCloudFailedLoginException
import subprocess
import time
from render_pencilkit import render_to_svg_and_html


def login():
    username = os.environ.get("ICLOUD_USERNAME")
    password = os.environ.get("ICLOUD_PASSWORD")

    if not username or not password:
        print("Please set ICLOUD_USERNAME and ICLOUD_PASSWORD environment variables.")
        sys.exit(1)

    cookie_dir = os.path.abspath(".cookies")
    if not os.path.exists(cookie_dir):
        os.makedirs(cookie_dir)

    api = PyiCloudService(username, password, cookie_directory=cookie_dir)

    if api.requires_2fa:
        print("Two-factor authentication required.")
        code = input("Enter the code you received of one of your approved devices: ")
        result = api.validate_2fa_code(code)

        if not result:
            print("Failed to verify 2FA code")
            sys.exit(1)

        if not api.is_trusted_session:
            print("Session is not trusted. Requesting trust...")
            result = api.trust_session()

            if not result:
                print(
                    "Failed to request trust. You may need to re-authenticate next time."
                )

    return api


def download_file(file_content_bytes, local_path, f_name="unknown"):
    print(f"  Attempting to write {f_name} to {local_path}...")
    try:
        with open(local_path, "wb") as f:
            f.write(file_content_bytes)
        print(f"  Written: {local_path}")
        return True
    except Exception as e:
        print(f"  Error writing {f_name} to {local_path}: {e}")
        return False


def generate_landing_page(output_base_dir, results):
    print("\nGenerating landing page...")
    html_path = os.path.join(output_base_dir, "index.html")

    with open(html_path, "w") as f:
        f.write("""<!DOCTYPE html>
<html>
<head>
    <title>ProDrafts Converted Notes</title>
    <style>
        body { font-family: -apple-system, sans-serif; background: #eee; padding: 40px; }
        .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr)); gap: 20px; }
        .card { background: white; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 15px rgba(0,0,0,0.1); transition: transform 0.2s; }
        .card:hover { transform: translateY(-5px); }
        .card a { text-decoration: none; color: inherit; display: block; }
        .thumb-box { width: 100%; height: 200px; background: #ddd; display: flex; align-items: center; justify-content: center; overflow: hidden; }
        .thumb-box img { width: 100%; height: 100%; object-fit: cover; }
        .info { padding: 15px; }
        .info .title { font-weight: bold; font-size: 1rem; margin-bottom: 5px; word-break: break-all; }
        .info .date { font-size: 0.8rem; color: #888; }
    </style>
</head>
<body>
    <h1>ProDrafts Converted Notes</h1>
    <div class="grid">
""")
        for r in results:
            # r = {'name': uuid, 'path': relative_path_to_index_html, 'thumb': relative_path_to_thumb}
            f.write(f"""
        <div class="card">
            <a href="{r["path"]}">
                <div class="thumb-box">
                    <img src="{r["thumb"]}" onerror="this.src='data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHdpZHRoPSIxMDAiIGhlaWdodD0iMTAwIj48cmVjdCB3aWR0aD0iMTAwJSIgaGVpZ2h0PSIxMDAlIiBmaWxsPSIjZGRkIi8+PHRleHQgeD0iNTAlIiB5PSI1MCUiIGRvbWluYW50LWJhc2VsaW5lPSJtaWRkbGUiIHRleHQtYW5jaG9yPSJtaWRkbGUiIGZpbGw9IiM5OTkiIGZvbnQtZmFtaWx5PSJzYW5zLXNlcmlmIj5ObyBUaHVtYm5haWw8L3RleHQ+PC9zdmc+'">
                </div>
                <div class="info">
                    <div class="title">{r["name"]}</div>
                </div>
            </a>
        </div>
""")
        f.write("""
    </div>
</body>
</html>
""")
    print(f"Landing page created: {html_path}")


def main():
    try:
        api = login()
        print("Login successful.")
    except PyiCloudFailedLoginException as e:
        print(f"iCloud login failed: {e}")
        sys.exit(1)

    root_path = "FOLDER::iCloud.draft::documents"
    output_base_dir = "converted_prodrafts"
    os.makedirs(output_base_dir, exist_ok=True)
    
    manifest_path = os.path.join(output_base_dir, "manifest.json")
    manifest = {}
    if os.path.exists(manifest_path):
        try:
            with open(manifest_path, "r") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    manifest = data
        except: pass

    print(f"\nScanning for ProDrafts projects in {root_path}...")

    results = []
    try:
        root_folder_data = api.drive.get_node_data(root_path)
        projects_metadata = root_folder_data.get("items", [])
        print(f"Found {len(projects_metadata)} potential projects.")

        for p_metadata in projects_metadata:
            try:
                p_id = p_metadata.get("drivewsid")
                p_name = p_metadata.get("name")  # UUID
                # Using etag for change detection as dateModified is often missing for folders
                p_version = p_metadata.get("etag") or p_metadata.get("dateCreated")

                project_local_dir = os.path.join(output_base_dir, p_name)
                os.makedirs(project_local_dir, exist_ok=True)

                # Check if we should skip
                if p_name in manifest:
                    m_val = manifest[p_name]
                    if m_val == p_version:
                        index_path = os.path.join(project_local_dir, "index.html")
                        if os.path.exists(index_path):
                            print(f"Skipping {p_name} (no changes)")
                            results.append({
                                "name": p_name,
                                "path": f"{p_name}/index.html",
                                "thumb": f"{p_name}/thumbnail.jpeg" if os.path.exists(os.path.join(project_local_dir, "thumbnail.jpeg")) else "",
                            })
                            continue
                    elif m_val == f"MISSING:{p_version}":
                        print(f"Skipping {p_name} (already identified as missing files)")
                        continue

                print(f"\nProcessing Project: {p_name} (ID: {p_id})")
                temp_project_data_dir = os.path.join(project_local_dir, "temp_data")
                os.makedirs(temp_project_data_dir, exist_ok=True)

                project_files_metadata = api.drive.get_node_data(p_id)
                files_metadata_list = project_files_metadata.get("items", [])

                downloaded_draw_data = False
                downloaded_sqlite = False
                thumb_downloaded = False

                for f_metadata in files_metadata_list:
                    f_name = f_metadata.get("name")
                    f_drivewsid = f_metadata.get("drivewsid")
                    f_type = f_metadata.get("type")
                    f_size = f_metadata.get("size")

                    if f_type == "FOLDER" or f_size == 0:
                        continue

                    if f_name not in ["draw", "draft.database", "thumbnail"]:
                        continue

                    file_id = f_drivewsid.split("::")[-1]
                    try:
                        print(f"  Downloading {f_name}...")
                        resp = api.drive.get_file(file_id, "iCloud.draft")
                        content = resp.content
                    except Exception as e:
                        print(f"  Error downloading {f_name}: {e}")
                        continue

                    if f_name == "draw":
                        if download_file(content, os.path.join(temp_project_data_dir, "draw.data"), f_name):
                            downloaded_draw_data = True
                    elif f_name == "draft.database":
                        if download_file(content, os.path.join(temp_project_data_dir, "draft.database.sqlite"), f_name):
                            downloaded_sqlite = True
                    elif f_name == "thumbnail":
                        if download_file(content, os.path.join(project_local_dir, "thumbnail.jpeg"), f_name):
                            thumb_downloaded = True

                if downloaded_draw_data and downloaded_sqlite:
                    draw_data_path = os.path.join(temp_project_data_dir, "draw.data")
                    db_path = os.path.join(temp_project_data_dir, "draft.database.sqlite")

                    svg_path, html_path = render_to_svg_and_html(draw_data_path, db_path, project_local_dir)
                    if svg_path:
                        results.append({
                            "name": p_name,
                            "path": f"{p_name}/index.html",
                            "thumb": f"{p_name}/thumbnail.jpeg" if thumb_downloaded or os.path.exists(os.path.join(project_local_dir, "thumbnail.jpeg")) else "",
                        })
                        manifest[p_name] = p_version
                        # Save manifest periodically or after each success
                        with open(manifest_path, "w") as f:
                            json.dump(manifest, f, indent=2, default=str)
                else:
                    print(f"  Skipping {p_name}: missing core data files.")
                    manifest[p_name] = f"MISSING:{p_version}"
                    with open(manifest_path, "w") as f:
                        json.dump(manifest, f, indent=2, default=str)

            except Exception as e:
                print(f"  Error processing project {p_name}: {e}")

        # Generate the landing page
        if results:
            generate_landing_page(output_base_dir, results)
        
        # Final manifest save
        with open(manifest_path, "w") as f:
            json.dump(manifest, f, indent=2, default=str)

    except Exception as e:
        print(f"Error accessing root: {e}")


if __name__ == "__main__":
    main()
