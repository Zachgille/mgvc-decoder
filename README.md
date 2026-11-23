# Panasonic MGVC Decoder

Reconstruct 12-bit 4:2:0 frames from synchronized AVC/MVC base and enhancement views. The toolkit parses the virtual stream mapping, extracts per-frame Panasonic shift metadata, and streams reconstructed samples to disk or an encoder. The native converter requires a verified shift map for a full conversion.

## Read the implementation

- [Reference reconstruction](scripts/mgvc_core.py) implements sample arithmetic and parses the disc mapping.
- [SEI scanner](scripts/h264_sei_scan.py) and [shift extractor](scripts/mgvc_shift_extract.py) inspect H.264 metadata.
- [Native converter](tools/src/mgvc_mvc_convert.c) applies per-component shifts to paired views. The [view extractor](tools/src/mgvc_mvc_extract.c) exposes the decoded inputs for inspection.

## Try the Python implementation

From the repository root, run the tests and generate a small arithmetic fixture using Python 3.11.

```sh
python -m unittest discover -s scripts -p "test_*.py"
python scripts/generate_synthetic.py --out-dir samples/synthetic
```

## Native build

The [Windows build script](scripts/build_mvc_tools.ps1) expects the following dependencies relative to the repository root. Install them locally before running the script.

| Dependency | Expected location |
| --- | --- |
| [edge264-mvc at f060567](https://github.com/jens-duttke/edge264-mvc/tree/f0605671910bc4ab0a23bd3da61bf2a8131996c5) | `tools/src/edge264-mvc-src/edge264-mvc-2026.06.27` |
| [mvc-source at c63e161](https://github.com/jens-duttke/mvc-source/tree/c63e1611f97b9ad4a476bfe2c233ebb12f675311) | `tools/src/mvc-source-src/mvc-source-main` |
| LLVM-MinGW | `tools/bin/llvm-mingw/llvm-mingw-20260616-msvcrt-x86_64` |

The converter accepts elementary streams and a shift map from your own source. Track selection, metadata verification, encoding, and mux settings depend on the disc. The public repository contains source and synthetic tests. Movie streams, encoded video and third-party binaries are excluded.
