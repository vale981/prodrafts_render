import os
import sys
from pyicloud import PyiCloudService
import json

def login():
    username = os.environ.get('ICLOUD_USERNAME')
    password = os.environ.get('ICLOUD_PASSWORD')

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
        print("Code validation result: %s" % result)

        if not result:
            print("Failed to verify 2FA code")
            sys.exit(1)

        if not api.is_trusted_session:
            print("Session is not trusted. Requesting trust...")
            result = api.trust_session()
            print("Session trust result %s" % result)

    return api

if __name__ == "__main__":
    api = login()
    print("Login successful.")

    root_path = "FOLDER::iCloud.draft::documents"
    print(f"\nListing projects in {root_path}...")
    
    try:
        data = api.drive.get_node_data(root_path)
        projects = data.get('items', [])
        print(f"Found {len(projects)} potential projects.")
        
        for p in projects:
            p_id = p.get('drivewsid')
            p_name = p.get('name')
            print(f"\nProject: {p_name} (ID: {p_id})")
            
            try:
                p_data = api.drive.get_node_data(p_id)
                files = p_data.get('items', [])
                for f in files:
                    f_name = f.get('name')
                    f_id = f.get('drivewsid')
                    print(f"  - {f_name} (Type: {f.get('type')})")
                    
                    # If it's a folder (like 'File'), list it too
                    if f.get('type') == 'FOLDER':
                        try:
                            f_data = api.drive.get_node_data(f_id)
                            for sub_f in f_data.get('items', []):
                                print(f"    -- {sub_f.get('name')}")
                        except:
                            pass
            except Exception as e:
                print(f"  Error listing project contents: {e}")
                
    except Exception as e:
        print(f"Error accessing root: {e}")
