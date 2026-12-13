# Network Health Monitor

Manual ISP probe tool for routine service checks, diagnosis of Bad targets,
fixed-rule verdicts, and comparison of two saved run files. The program has no
scheduler, database, history store, email alerts, or HTML report.

## Prepare a probe checkout

Requirements: Python 3.11+, curl 7.70+, `ping`, and `tracert` on Windows or
`traceroute` on Linux. The application dependencies are listed in
`requirements.txt`.

On Windows PowerShell:

```powershell
python -m pip install -r requirements.txt
Copy-Item settings.example.yaml settings.yaml
```

Edit `settings.yaml` and set `operator_name` and `probe_name` for your probe. Keep network
ownership ranges unset until the operator supplies them. Review
`targets/starter.yaml`; global service regions are marked as assumptions in
its notes. Update target domains and regions for the actual probe before
using the measurements to make operational decisions.

Run from the project directory:

```powershell
$env:PYTHONPATH = "src"
python -m network_health_monitor --settings settings.yaml check
python -m network_health_monitor --settings settings.yaml check --host www.youtube.com
python -m network_health_monitor --settings settings.yaml check_all
python -m network_health_monitor --settings settings.yaml diagnose www.youtube.com
python -m network_health_monitor compare results\OURS.json results\THEIRS.json
```

`check` runs targets marked `quick: true`; `check --host HOST` performs only
routine checks for one host. `check_all` checks every target. `diagnose HOST`
is the deep customer-complaint workflow and checks references only when
needed. Add `--verbose` to print individual measurements.

### Easy Windows launch

Double-click `Run Monitor.bat` and choose a quick check, full check, one-host
check, deep diagnosis, a verbose quick check, or the results folder. In VS
Code, **Ctrl+Shift+B** runs the quick check. Use **Terminal → Run Task…** to
choose another operation or the verbose quick check.
Reports are saved in the `results` folder.

By default the terminal prints probe checks, one progress line per target,
retests, route hops during deep diagnosis, a time summary, and the JSON path.
Add `--verbose` for each DNS, HTTPS, and ping step.

`diagnose HOST --outside FILE` accepts another probe's JSON file and compares
the matched host without making network requests for the comparison itself.
The standalone `compare OURS.json THEIRS.json` command is entirely read-only.
Run files are written under `output_dir` with unique UTC-based names.

The starter configuration is an example. Its `probe_name: REQUIRED`
placeholder is intentionally rejected until replaced. Region thresholds are
starting estimates from the approved brief; validate them against real probe
measurements before relying on verdicts.

## Development checks

Run the offline test suite from the project directory:

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

Tests use saved trace text, synthetic reference evidence, and mocked
measurements; they do not contact probe targets.
