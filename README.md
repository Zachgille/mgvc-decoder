<p align="center">
  <img src="docs/assets/MGVC_Banner.png" alt="MGVC Decoder: rebuilding 12-bit video from Panasonic MGVC Blu-ray streams" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white" alt="Python 3.11">
  <img src="https://img.shields.io/badge/C-native%20converter-A8B9CC?logo=c&logoColor=white" alt="C native converter">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="MIT License"></a>
</p>

# MGVC Decoder

A few Japanese Blu-ray discs from Panasonic use a format called **MGVC** (Master Grade Video Coding) to store 12-bit color instead of the usual 8-bit. A normal Blu-ray player only shows the 8-bit picture and ignores the rest. This project reads the hidden extra data and rebuilds the full 12-bit frames, which have smoother gradients and less banding.

> [!IMPORTANT]
> **No disc content is included, and this project does not decrypt discs.** It works on unencrypted video streams from a disc you own. This repository contains only source code and made-up test data: no movie streams, encoded video, or third-party programs.

> [!NOTE]
> **Status:** the 12-bit reconstruction works and is tested. Encoding the result into a playable 12-bit HEVC file with the disc's audio, subtitles, and chapters is the goal, and it is not finished yet. See [Project Status](#project-status).

I built this because there is almost no public information on how MGVC stores its extra bits. I worked it out from Panasonic's patent, a real disc, and the bitstreams themselves, and wrote the tools to check every step.

## Table of Contents

- [Features](#features)
- [Quick Start](#quick-start)
- [Usage](#usage)
- [How MGVC Works](#how-mgvc-works)
- [Architecture](#architecture)
- [Running the Tests](#running-the-tests)
- [Project Status](#project-status)
- [FAQ](#faq)
- [Project Layout](#project-layout)
- [License](#license)

## Features

- **Finds the main movie.** Reads the disc's small playlist files to find the main feature and its chapters, without opening the large video files.
- **Pulls out both video streams.** Extracts the 8-bit base view and the MGVC enhancement view from a Blu-ray `.m2ts` file. The enhancement view uses a stream type that FFmpeg does not reliably show.
- **Reads the per-frame shift values.** Finds Panasonic's hidden shift values inside the video's SEI messages (small metadata packets in H.264 video).
- **Two implementations of the math.** A clear Python version that checks every sample, and a fast C converter for a full film.
- **Refuses to guess.** The full converter will not run on shift values that have not been marked as checked, so an unproven guess cannot quietly produce a wrong film.
- **Chapters.** Makes a Matroska chapter file for the movie from the disc's playlist.

## Quick Start

You can try the Python tools without a disc. They come with made-up test data.

### Prerequisites

- [Git](https://git-scm.com/downloads)
- [Python 3.11](https://www.python.org/downloads/). The Python tools use only the standard library, so there is nothing else to install.

### 1. Get the code

```shell
git clone https://github.com/Zachgille/mgvc-decoder.git
cd mgvc-decoder
```

### 2. Run the tests

```shell
python -m unittest discover -s scripts -p "test_*.py"
```

You should see `Ran 15 tests` and `OK`.

### 3. Try the math on a tiny example

```shell
python scripts/mgvc_core.py selftest
python scripts/generate_synthetic.py --out-dir samples/synthetic
```

`selftest` runs the worked example from Panasonic's patent (see [How MGVC Works](#how-mgvc-works)). `generate_synthetic.py` writes a tiny 8×4 base frame, an enhancement frame, and the rebuilt 12-bit frame to `samples/synthetic`, along with a `report.json` that shows the values.

### 4. Build the native tools (Windows, optional)

You only need these for real discs. The build script expects three third-party projects in these folders. They are not included, so download them first.

| Dependency | Put it in |
| --- | --- |
| [edge264-mvc at f060567](https://github.com/jens-duttke/edge264-mvc/tree/f0605671910bc4ab0a23bd3da61bf2a8131996c5) | `tools/src/edge264-mvc-src/edge264-mvc-2026.06.27` |
| [mvc-source at c63e161](https://github.com/jens-duttke/mvc-source/tree/c63e1611f97b9ad4a476bfe2c233ebb12f675311) | `tools/src/mvc-source-src/mvc-source-main` |
| [LLVM-MinGW](https://github.com/mstorsjo/llvm-mingw/releases) | `tools/bin/llvm-mingw/llvm-mingw-20260616-msvcrt-x86_64` |

Then run:

```powershell
.\scripts\build_mvc_tools.ps1
```

This builds `tools\bin\mgvc_mvc_extract.exe` and `tools\bin\mgvc_mvc_convert.exe`.

## Usage

These steps work on the files from your own MGVC disc. File names such as `00002.m2ts` and `00800.mpls` are examples; yours may differ.

### 1. Find the main movie

List the disc image's contents with [7-Zip](https://www.7-zip.org/), copy out the small `PLAYLIST` and `CLIPINF` folders, then:

```shell
7z l -slt disc.iso > listing.txt
python scripts/analyze_bluray.py --listing listing.txt --metadata-root bdmv-metadata --out analysis.json
```

`analysis.json` lists each playlist, its clips, and its video streams, so you can tell which `.m2ts` file is the movie. Add `--edl EDL.bin` to include the MGVC mapping file.

### 2. Extract the two video streams

```shell
python scripts/m2ts_extract_pid.py 00002.m2ts --stream-type 0x1b --output base.264 --report base.json
python scripts/m2ts_extract_pid.py 00002.m2ts --stream-type 0x20 --output dependent.mvc --report dependent.json
```

`0x1b` is the 8-bit base view, and `0x20` is the enhancement (dependent) view. Each report records byte counts and a SHA-256 hash so the run can be repeated exactly. Add `--seconds 10` to pull out a short test clip first.

### 3. Read the shift values

```shell
python scripts/mgvc_shift_extract.py dependent.mvc --json shifts.json --tsv shifts.tsv
```

This writes one shift value per frame, marked `observed_candidate`. If you want to see every SEI message in the stream first, run `python scripts/h264_sei_scan.py dependent.mvc --output sei.json`.

### 4. Check a short sample

Decode a few frames, rebuild them with the Python reference, and look at the report and images:

```shell
tools/bin/mgvc_mvc_extract.exe base.264 dependent.mvc base.yuv dependent.yuv info.json 48
python scripts/reconstruct_sample.py --base base.yuv --enhancement dependent.yuv --width 1920 --height 1080 --shift-map shifts.json --output sample.yuv12le --report sample.json --visual-dir visuals
```

When you are satisfied the shifts are right, run step 3 again with `--status verified --verification-note "what you checked"`.

### 5. Convert the full movie

```shell
tools/bin/mgvc_mvc_convert.exe base.264 dependent.mvc shifts.tsv movie.yuv12le report.json 0
```

The `0` means every frame. The output is raw 12-bit video, about **1 TB for a two-hour 1080p film**, so use `-` instead of a file name to stream it straight into an encoder. Add `--threads N` to use more CPU cores.

### 6. Make chapters

```shell
python scripts/generate_chapters.py --mpls 00800.mpls --clip-id 00002 --xml chapters.xml --report chapters.json
```

## How MGVC Works

An MGVC disc uses the same multiview coding (MVC) that 3D Blu-rays use for the second eye. Instead of a second view of the scene, the second stream carries **corrections** for the first.

Each 12-bit sample is the 8-bit base sample moved up four bits, plus a correction. The base view went through lossy compression, so it is not simply the top eight bits of the original. The correction has to fix that error as well, which is why it is a full byte rather than just the four missing bits.

```text
correction = enhancement - 127
output     = (base << 4) + (correction << max(shift - 8, 0))
```

Corrections are stored centered on 127 so they can be negative. The frame's shift value decides how far the correction is moved before it is added. This is the fixed 12-bit formula from paragraphs 0188–0192 of Panasonic's patent, [US9392246B2](https://patents.google.com/patent/US9392246B2).

**Worked example** (the patent's own example, which `selftest` checks):

| | Value | Bits |
| --- | ---: | --- |
| Base sample, moved up 4 bits | 146 → 2336 | `1001 0010 0000` |
| Correction | + 188 | `0000 1011 1100` |
| Rebuilt 12-bit sample | = 2524 | `1001 1101 1100` |

A perfect base would have been 157. The base on the disc is 146 because of compression, and the correction brings the result back to the original value. In this example the correction is a plain positive number; on the disc it is centered on 127, as in the formula above.

On the disc I tested, the shift values are hidden inside nested SEI messages in the MVC stream: an outer *MVC scalable nesting* message (type 37) wraps an *unregistered user data* message (type 5) with Panasonic's ID and the signature `12MD`, followed by one byte per frame. The full layout is in the docstring of [`mgvc_shift_extract.py`](scripts/mgvc_shift_extract.py).

## Architecture

<p align="center">
  <img src="docs/assets/MGVC_Pipeline.png" alt="MGVC decoder pipeline diagram" width="100%">
</p>

**Main parts**

- **Disc analyzer** ([`analyze_bluray.py`](scripts/analyze_bluray.py)). Reads playlist and clip files to find the movie. It never opens the large video files or writes to the disc image.
- **Stream extractor** ([`m2ts_extract_pid.py`](scripts/m2ts_extract_pid.py)). Pulls one video stream out of a Blu-ray transport file and records hashes for reproducibility.
- **SEI scanner and shift extractor** ([`h264_sei_scan.py`](scripts/h264_sei_scan.py), [`mgvc_shift_extract.py`](scripts/mgvc_shift_extract.py)). The scanner lists every metadata message without assuming a layout. The extractor reads Panasonic's shift values from it.
- **Python reference** ([`mgvc_core.py`](scripts/mgvc_core.py), [`reconstruct_sample.py`](scripts/reconstruct_sample.py)). Does the math one sample at a time, counts any values that had to be clipped, and records every choice it made.
- **Native converter** ([`mgvc_mvc_convert.c`](tools/src/mgvc_mvc_convert.c)). Decodes both views with edge264-mvc (which can use several threads), applies the same math in C, and streams 12-bit frames to a file or an encoder. [`mgvc_mvc_extract.c`](tools/src/mgvc_mvc_extract.c) writes the decoded views out for inspection.

There are two implementations on purpose. The Python version is slow but easy to read and test, so it is the reference for what correct output looks like. Pure Python is far too slow for a feature film, so the C converter does the real work. Short samples are rebuilt with the Python version first to check the shift values and settings.

The tools treat every shift map as evidence that has to be checked. The extractor marks its output as a candidate, and the full converter refuses a candidate unless you add `--allow-unverified`. This keeps a wrong guess about Panasonic's format from silently producing a wrong film.

The diagram is drawn from code in [`docs/assets/make_diagrams.py`](docs/assets/make_diagrams.py), and the banner in [`docs/assets/make_banner.py`](docs/assets/make_banner.py). Run either with Python and Matplotlib to redraw it.

## Running the Tests

| What it checks | Command |
| --- | --- |
| 15 unit tests: disc playlists, chapters, SEI parsing, stream extraction, the math, and shift extraction | `python -m unittest discover -s scripts -p "test_*.py"` |
| The patent's worked example | `python scripts/mgvc_core.py selftest` |
| A full small frame, from 8-bit inputs to a 12-bit output | `python scripts/generate_synthetic.py --out-dir samples/synthetic` |

All tests use made-up data, so they do not need a disc.

## Project Status

| Part | Status |
| --- | --- |
| Find the movie and its chapters | Done |
| Extract the base and enhancement streams | Done |
| Read the per-frame shift values | Done, tested on one disc |
| Rebuild 12-bit frames (Python and C) | Done |
| Encode to 12-bit HEVC in MKV with audio, subtitles, and chapters | Not finished |

I have tested on one disc so far: Panasonic's Japanese release of *The Wind Rises* (VWBS-1531). Other MGVC discs may store their metadata differently, which is one reason the tools check everything instead of assuming.

## FAQ

**Does this include any movies or decrypt discs?**
No. It works only on unencrypted streams from a disc you own, and the repository contains no disc content.

**Which discs use MGVC?**
A small number of Japanese Blu-ray releases from Panasonic. This project has been tested on one of them so far (see [Project Status](#project-status)).

**The converter says "refusing full output without --allow-unverified."**
Your shift map is still marked as a candidate. Check a short sample first (Usage step 4), then run `mgvc_shift_extract.py` again with `--status verified`.

**Why not just use FFmpeg to extract the streams?**
FFmpeg does not reliably show the enhancement stream (type `0x20`) on its own, so `m2ts_extract_pid.py` extracts it directly.

**Can I watch the output?**
Not directly yet. The output is raw 12-bit video with no audio. Turning it into a normal video file is the unfinished final step.

**The build script cannot find clang.**
Check that LLVM-MinGW is unpacked into exactly the folder in the table above, including the version number in the folder name.

## Project Layout

| Folder | What is in it |
| --- | --- |
| `scripts` | The Python tools and their tests (`test_*.py`) |
| `tools/src` | The C converter and view extractor |
| `tools/bin` | Built programs and LLVM-MinGW (not in Git) |
| `docs/assets` | README images and the code that draws them |

## License

The code in this repository is released under the [MIT License](LICENSE).

The license covers this code only. It does not grant any rights to Panasonic's MGVC format or patents, or to edge264-mvc, mvc-source, and LLVM-MinGW, which have their own licenses and are not included. Use this project only with discs you own.
