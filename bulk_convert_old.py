import os
import sys
import shutil
from pyicloud import PyiCloudService
from pyicloud.exceptions import PyiCloudFailedLoginException
import subprocess
import time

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

def download_file(response, local_path):
    with open(local_path, 'wb') as f:
        f.write(response.content)
        print(f"  Downloaded: {local_path}")

        return True

def convert_project(project_dir, output_dir):
    print(f"Converting project in {project_dir}...")
    # Store original current working directory
    original_cwd = os.getcwd()
    # Change to project's temporary download directory for converter scripts
    os.chdir(project_dir)

    # Call render_pencilkit.py
    print("  Running render_pencilkit.py...")
    try:
        subprocess.run(
            ['steam-run', 'pixi', 'run', 'python', os.path.join(original_cwd, 'render_pencilkit.py')], 
            check=True
        )
        # Copy outputs from the temporary project dir to the final output dir
        shutil.copy('drawing.svg', output_dir)
        shutil.copy('index.html', output_dir)
        print("  render_pencilkit.py completed.")
    except subprocess.CalledProcessError as e:
        print(f"  render_pencilkit.py failed: {e}")
    except FileNotFoundError as e:
        print(f"  render_pencilkit.py script not found: {e}")
    

    # Change back to original working directory
    os.chdir(original_cwd)
    print(f"Finished converting project in {project_dir}.")

def main():
    try:
        api = login()
        print("Login successful.")
        print(f"Type of api.drive: {type(api.drive)}")
    except PyiCloudFailedLoginException as e:
        print(f"iCloud login failed: {e}")
        sys.exit(1)

    root_path = "FOLDER::iCloud.draft::documents"
    output_base_dir = "converted_prodrafts"
    os.makedirs(output_base_dir, exist_ok=True)

    print(f"\nScanning for ProDrafts projects in {root_path}...")

    try:
        root_folder_data = api.drive.get_node_data(root_path)
        projects_metadata = root_folder_data.get("items", [])
        print(f"Found {len(projects_metadata)} potential projects.")

        for p_metadata in projects_metadata:
            p_id = p_metadata.get("drivewsid")
            p_name = p_metadata.get("name")  # This is the UUID

            project_local_dir = os.path.join(output_base_dir, p_name)
            os.makedirs(project_local_dir, exist_ok=True)

            print(f"\nProcessing Project: {p_name} (ID: {p_id})")

            temp_project_data_dir = os.path.join(project_local_dir, "temp_data")
            os.makedirs(temp_project_data_dir, exist_ok=True)

            try:
                # Get metadata for files within this project folder
                project_files_metadata = api.drive.get_node_data(p_id)
                files_metadata_list = project_files_metadata.get("items", [])
                
                downloaded_draw_data = False
                downloaded_sqlite = False

                for f_metadata in files_metadata_list:
                    f_name = f_metadata.get("name")
                    f_drivewsid = f_metadata.get("drivewsid")
                    f_type = f_metadata.get("type")
                    f_size = f_metadata.get("size")

                    if f_type == 'FOLDER':
                        print(f"  {f_name} is a folder. Skipping download.")
                        continue
                    if f_size == 0:
                        print(f"  {f_name} is a zero-byte file. Skipping download.")
                        continue

                    # Extract the UUID from f_drivewsid
                    # f_drivewsid example: FILE::iCloud.draft::BEFA8D59-25A1-4734-A36D-CF7B0ADADD34
                    parts = f_drivewsid.split('::')
                    file_id = parts[-1] # The last part is the UUID

                    # Get the actual DriveNode for the file
                    try:
                        print(f"  Attempting to get file node for {f_name} (ID: {file_id}, Container: iCloud.draft)...")
                        file_node = api.drive.get_file(file_id, "iCloud.draft")

                    except Exception as e:
                        print(f"  Error getting file node for {f_name} (ID: {file_id}): {e}. Skipping.")
                        continue

                    if file_node is None:
                        print(f"  Warning: File node for {f_name} in project {p_name} is None. Skipping.")
                        continue


                    if f_name == "draft.data":
                        if download_file(file_node, os.path.join(temp_project_data_dir, f_name)):
                            downloaded_draw_data = True
                    elif f_name == "draft.database":
                        if download_file(
                            file_node,
                            os.path.join(temp_project_data_dir, "draft.database.sqlite")
                        ):
                            downloaded_sqlite = True
                    elif f_name == "thumbnail":
                        download_file(
                            file_node,
                            os.path.join(temp_project_data_dir, "thumbnail.jpeg")
                        )

                if downloaded_draw_data and downloaded_sqlite:
                    convert_project(temp_project_data_dir, project_local_dir)
                else:
                    print(
                        f"  Skipping conversion for {p_name}: missing draft.data or draft.database.sqlite"
                    )

            except Exception as e:
                print(f"  Error processing project {p_name}: {e}")
            finally:
                if os.path.exists(temp_project_data_dir):
                    shutil.rmtree(temp_project_data_dir)

    except Exception as e:
        print(f"Error accessing root: {e}")

if __name__ == "__main__":
    main()
