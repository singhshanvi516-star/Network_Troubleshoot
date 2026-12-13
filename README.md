# Network Health Monitor

This is a small tool that checks whether your internet connection can reach
common websites and services. It measures how long responses take, whether
some checks fail, and whether a problem seems to affect one website or many.
It can also save a report that you can share with another person.

You do not need to know networking to run the normal checks. The steps below
are for a Windows PC.

## The project at a glance

Think of the program as a tester standing beside your computer. It asks a few
questions of selected websites, collects the replies, then saves the evidence
so you or a support person can review it.

```text
  Your PC       Home/office router       Internet route        Website
     |                  |                      |                   |
     |--- small checks ->|--------------------->|------------------>|  Is it reachable?
     |<-- replies -------|<---------------------|<------------------|  How long did it take?
     |
     +--> program compares the measurements with its guide values
          and saves a dated JSON results file
```

The checks help answer **where should I look next?** They provide clues about
your connection and the website; they do not automatically repair a problem.

## What you need

- A Windows 10 or Windows 11 PC connected to the network you want to check.
- Python 3.11 or newer installed. During installation, select **Add Python to
  PATH** if the installer offers that option.
- An internet connection while installing the small Python packages and while
  running a check.
- The complete project folder copied to your PC. Keep the folders and files
  together; do not move `Run Monitor.bat` by itself.

The program uses Windows `ping` and `tracert` tools and the `curl` program.
Recent Windows versions normally include them.

## First-time setup

1. Open the project folder in File Explorer.
2. Find the address bar at the top of the window, type `powershell`, and press
   Enter. This opens PowerShell in the project folder.
3. Copy and run these commands one at a time:

   ```powershell
   python --version
   python -m pip install -r requirements.txt
   Copy-Item settings.example.yaml settings.yaml
   ```

   The first command should show Python 3.11 or newer. If Windows says Python
   cannot be found, install Python and reopen PowerShell.

4. Open `settings.yaml` in Notepad. Change `probe_name` to a short name for
   this PC, such as `Office-Laptop`. You can also change `operator_name`.
   Save the file. Leave the other settings as they are unless your network
   administrator has asked you to change them.
5. Close PowerShell. Double-click **Run Monitor.bat** whenever you want to
   start the program.

Setup only needs to be done once on each PC. The batch file does not install
anything; it starts the program using the settings you saved.

```text
ONE-TIME SETUP
Install Python --> install project packages --> name this PC in settings.yaml
                                                        |
                                                        v
EVERY CHECK                                  Double-click Run Monitor.bat
```

Python runs the project. The packages are helper parts it needs. The settings
file gives the report a probe name and tells the program which websites to
check.

## Run a check

Double-click **Run Monitor.bat** and choose an option by typing its number:

| Menu choice | What it does |
| --- | --- |
| 1 — Quick daily check | Checks the usual set of websites and services. This is the best choice for a regular check. |
| 2 — Check all configured targets | Checks every website listed in the target list. |
| 3 — Quick check one website | Checks one website you enter. Example: `www.youtube.com`. |
| 4 — Deep diagnosis | Runs a more detailed investigation of one website. It may take longer. |
| 5 — Open saved results folder | Opens the folder containing reports. |
| 6 — Quick check with each step shown | Runs the regular check and prints more detail while it works. |

For choices 3 and 4, enter only the website name, such as `www.youtube.com`;
you usually do not need to type `https://`.

```text
Choose a check
      |
      +-- Quick check ----------> regular websites and services
      +-- Check all ------------> every website in the list
      +-- One website ----------> only the site you enter
      +-- Deep diagnosis -------> extra checks if a site needs investigation
      +-- Open results ---------> view files from earlier runs
```

The quick check is the easiest place to start. Use a one-website check when
someone reports a problem with one service. Use deep diagnosis when you need
more detail about that service; it can take longer because it checks more
evidence.

Keep the black PowerShell window open until the run finishes. At the end it
shows where it saved the report. If you need to stop a run, press **Ctrl+C**;
the report may then be marked incomplete.

## Where the reports are saved

Reports are saved inside the project's `results` folder. The folders separate
the two report types:

- `results\json` contains the detailed machine-readable results. Use this file
  when another person or tool needs all the measurements.
- `results\sheets` contains the Excel reader report, when one has been created.
  Use this when you want to show the results to someone in a spreadsheet.

Each filename includes the date so you can tell runs apart. For example:

- `Network_Monitor_Results_2026-12-13.json`
- `Network_Monitor_Reader_Report_2026-12-13.xlsx`

The program creates the JSON report when a check runs. The Excel file is a
separate reader-friendly report and is not automatically rebuilt by every
check. The JSON contains the full results; the spreadsheet is intended to be
easier to browse and present.

```text
One completed check
       |
       +--> results\json\...date....json       Full detailed evidence
       |
       +--> results\sheets\...date....xlsx    Easier spreadsheet view
```

The JSON is the original detailed record. The Excel workbook is a presentation
copy for people who prefer rows, columns, and sheets. Keep the date in the
filename when sharing so everyone knows which run it describes.

## Understand the result words

- **Healthy** means the measured checks were within this program's normal
  guide values.
- **Warning** means one or more results were slower or less reliable than the
  normal guide, but did not cross the Bad limit.
- **Bad** means one or more results crossed a Bad limit or repeatedly failed.
- **Incomplete** means the run stopped before it could finish all its checks.
- **Invalid run** means the program could not trust the result because a local
  probe check failed or could not be measured.

The overall result uses the most serious measured rating. A single Warning or
Bad item can make a website's overall rating Warning or Bad. Read the
“Rating trigger(s)” under each website to see which measurement caused it.

```text
Each measurement gets a label
   Healthy   Warning   Bad
      \         |       /
       +--------+------+
                |
     The most serious label becomes
       the website's overall rating
                |
      Read “Rating trigger(s)” to see why
```

Some useful measurement names:

- **Ping / response time:** how long it takes for a small check to travel to a
  service and get a reply. Lower is generally quicker.
- **Packet loss:** how many small checks did not receive a reply. The report
  shows the total replies and packets sent.
- **Jitter:** how much ping time changes from one ping to the next. Large
  changes can make calls or live video feel uneven.
- **DNS / URL lookup:** how long the computer takes to find the address for a
  website.
- **Connect and TLS:** time spent establishing the secure connection to a
  website.
- **Server wait:** time from completing the secure connection until the
  website starts responding.
- **Time to first byte and total time:** extra timing details shown for
  context; they do not determine the website rating in the current profile.

If many unrelated sites are affected at the same time, the issue may be with
your local network or internet connection. If only one site is affected, the
problem may be specific to that site or its route. These reports provide
clues; they do not prove exactly where a fault is.

```text
Several unrelated sites show trouble? --> Check PC, router, or shared internet path
One site shows trouble? ---------------> Check that service or its route
Only ping shows trouble? --------------> The site may limit ping; check HTTPS too
```

This is a way to narrow the next question, not a guaranteed diagnosis. Compare
the “Rating trigger(s)” and the other sites before deciding what to do.

## Important limits

The checks are brief screening checks, not a continuous service monitor and
not a guarantee or formal internet-provider compliance test. A normal run
sends 30 pings per target. That is enough to notice obvious trouble, but not
enough to confirm extremely small packet-loss rates. A website may also block
or limit ping while its regular website service still works.

The thresholds are guides. The jitter guide is intended for this wired
Ethernet probe. Connect and TLS ratio guides are rules made for this program
and are not official internet standards. Results can vary with time, the
website, Wi-Fi versus Ethernet, VPN use, and the route taken by your traffic.

The sample website list is an example. You can edit `targets/starter.yaml` to
change which sites are checked, but keep the same structure and use a region
name that exists in `profiles/default.yaml`. If you are not comfortable
editing YAML files, ask someone familiar with the project to make that change.

## If something goes wrong

- **“Python was not found”**: install Python 3.11 or newer, enable **Add
  Python to PATH**, then reopen the project folder and try again.
- **Package installation fails**: check that the PC is online, then run
  `python -m pip install -r requirements.txt` again from PowerShell in the
  project folder.
- **The program says `probe_name` must be set**: open `settings.yaml`, replace
  `REQUIRED` with a name for this PC, and save it.
- **A website shows Bad but opens in your browser**: some websites block ping
  or restrict automated requests. Check the rating trigger and other websites
  before assuming your connection is broken.
- **You cannot find the report**: use menu choice 5, or open the project's
  `results` folder in File Explorer.

To compare two JSON reports without running network checks, open PowerShell
in the project folder and run:

```powershell
$env:PYTHONPATH = "src"
python -m network_health_monitor compare "results\json\first-report.json" "results\json\second-report.json"
```

Replace the example filenames with the actual report names. This comparison
prints a summary in PowerShell; it does not create a new Excel report.
