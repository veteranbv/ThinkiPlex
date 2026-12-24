# Installation

This guide will walk you through the process of installing ThinkiPlex on your system.

## Prerequisites

Before installing ThinkiPlex, ensure that you have the following prerequisites:

- Python 3.9 or higher
- Docker (optional, but recommended for the PHP downloader)
- ffmpeg (required for media processing)

### Installing ffmpeg

ffmpeg is required for media processing, including adding metadata to videos and extracting audio.

#### On macOS:

```bash
brew install ffmpeg
```

#### On Ubuntu/Debian:

```bash
sudo apt-get update
sudo apt-get install ffmpeg
```

#### On Windows:

Download the latest build from [ffmpeg.org](https://ffmpeg.org/download.html) and add it to your PATH.

## Installing ThinkiPlex

ThinkiPlex runs from a copy of its repository. It is not on PyPI, so a package with this name there would not be ours.

```bash
# Clone the repository
git clone https://github.com/veteranbv/ThinkiPlex.git
cd ThinkiPlex

# Create a virtual environment (recommended)
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install the package and what it needs
pip install -e .
```

Run the commands of the other guides in this folder too. The configuration, the courses and the PHP downloader are found there.

For development, you can install additional development dependencies:

```bash
pip install -e ".[dev]"
```

## Verifying Installation

To verify that ThinkiPlex is installed correctly, run:

```bash
thinkiplex --help
```

You should see a help message listing the available command-line options.

## Next Steps

Now that you have installed ThinkiPlex, you can proceed to the [Configuration Guide](configuration.md) to set up your courses.
