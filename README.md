# ProDr: ProDrafts iCloud Converter

ProDr is a tool for converting ProDrafts notes from iCloud Drive into SVGs and XJournal++ (.xopp) files. It works by decoding Apple's PencilKit binary format.

**Note:** This project was vibe coded. It is a collection of heuristics and reverse-engineered protobuf logic that works for the author's specific note library.

## Technical Details

- **PencilKit Decoding:** Parses `draw.data` using `bbpb`. Uses heuristics to determine point size and filter out coordinate origin jumps (points near 0,0).
- **Transformations:** Applies affine matrices found in stroke metadata to handle lasso-moved/scaled selections.
- **Incremental Sync:** Tracks folder ETags in a `manifest.json` to avoid redundant downloads.
- **Aesthetic:** Uses constant stroke widths mapped to ink types. Widths are scaled proportionally by the transformation matrix magnitude.
- **NixOS Module:** Provides a systemd-based sync timer and a simple `http.server` to browse the generated files.

## Limitations

- **Heuristic-based:** The point parsing relies on finding a `point_size` that fits the blob length. It may fail on unknown PencilKit versions.
- **Constant Widths:** Mid-stroke variable pressure/width is intentionally ignored and replaced with a single scaled width for the entire stroke.
- **Incomplete Ink Support:** Only supports standard Pen, Fountain Pen, Marker, Pencil, and Crayon. Other PencilKit tools may fallback to a default pen.
- **Security:** Initial 2FA must be handled manually via CLI. App-specific passwords are required for iCloud login.

## Setup & Authentication

### 1. Initial 2FA (Mandatory)
iCloud requires interactive Two-Factor Authentication (2FA) for the first login. This cannot be done headlessly. 

**For NixOS/System Module:**
Run the sync manually once as the `prodr` user to handle the prompt:
```bash
sudo -u prodr prodr-sync
```

**For Manual/Pixi Setup:**
```bash
pixi run python bulk_convert.py
```

Follow the prompt to enter the code sent to your Apple device. This will save a session token in your `dataDir` (default `/var/lib/prodr/.cookies/` or `.cookies/` locally), which the automated timer will use for subsequent runs.

### 2. Secrets Management
The `secretPath` (NixOS) or environment variables should point to a file/exports containing:
```env
ICLOUD_USERNAME=your@email.com
ICLOUD_PASSWORD=your-app-specific-password
```

## NixOS Usage

```nix
{
  inputs.prodr.url = "github:vale981/prodrafts_render";
  
  outputs = { self, nixpkgs, prodr, ... }: {
    nixosConfigurations.host = nixpkgs.lib.nixosSystem {
      modules = [
        prodr.nixosModules.default
        ({ config, ... }: {
          # Agenix secret definition
          age.secrets.icloud.file = ./secrets/icloud.age;
          age.secrets.icloud.owner = "prodr";

          services.prodr = {
            enable = true;
            secretPath = config.age.secrets.icloud.path;
          };
        })
      ];
    };
  };
}
```

## Manual Setup

Requires `pixi`.

1. `export ICLOUD_USERNAME='...' ICLOUD_PASSWORD='...'`
2. `pixi run python bulk_convert.py`

Initial run will prompt for 2FA. Cookies are saved to `.cookies/`.

## License

MIT
