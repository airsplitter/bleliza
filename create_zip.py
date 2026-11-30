import shutil
import os

zip_name = 'bleliza_utilities'
dir_name = 'bleliza_utilities'

# Remove old zip if it exists
if os.path.exists('bleliza_texturetools.zip'):
    os.remove('bleliza_texturetools.zip')
    print("Old zip removed.")

if os.path.exists(f'{zip_name}.zip'):
    os.remove(f'{zip_name}.zip')

import zipfile
with zipfile.ZipFile(f"{zip_name}.zip", "w", zipfile.ZIP_DEFLATED) as zf:
    for name in sorted(os.listdir(dir_name)):
        if name.endswith(".py"):
            zf.write(os.path.join(dir_name, name), f"{dir_name}/{name}")
print(f"{zip_name}.zip created successfully.")
