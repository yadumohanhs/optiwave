# Contributing to OptiWave

Thanks for your interest in contributing to **OptiWave**! Bug reports, feature requests, documentation improvements, and pull requests are all welcome.

## Getting Started

1. Fork the repository and clone your fork:
   ```bash
   git clone https://github.com/yadumohanhs/optiwave.git
   cd optiwave
   ```
2. Create a branch for your change:
   ```bash
   git checkout -b fix/short-description
   ```
3. Run locally:
   - **Desktop edition (GTK4):** `python3 optiwave.py`
   - **Web edition (zero Python deps):** `python3 optiwave_web.py`
   - **Audio CD ripper CLI:** `python3 optiwave_ripper.py`

## Checks Before Opening a PR

Make sure syntax checks pass for Python and shell scripts:

```bash
python3 -m py_compile optiwave.py optiwave_web.py optiwave_ripper.py
bash -n run.sh install.sh optiwave_setup.sh
```

Also please avoid committing:
- Hardcoded personal paths (like `/home/<username>/...`)
- Temporary files, `__pycache__/`, disc images (`*.iso`), or ripped audio files

## Reporting Issues

Use the issue templates under `.github/ISSUE_TEMPLATE/` and include:
- Your OS (Linux distro / Windows version / macOS version)
- Whether you're using the GTK4 Desktop or Web edition
- Whether `mpv` / `cdparanoia` are installed and any relevant terminal output

## License

By contributing to OptiWave, you agree that your contributions will be licensed under the [MIT License](LICENSE).
