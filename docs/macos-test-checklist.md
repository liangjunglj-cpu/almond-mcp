# almondbridge on Rhino 8 for Mac: test checklist (about 30 minutes)

Nobody has run Almond in Rhino on a Mac yet. The Mac package builds, and everything around Rhino is tested on a Mac
by CI, but only a person with a Mac and Rhino 8 can check the rest. Until this list passes, the Mac package is
published only as a beta pre-release (`almondbridge <version>-beta.N`); once it passes, the next release builds it with
`tools/build_yak.ps1 -MacPrerelease ""` as a plain version. A published version can never be replaced.

You type or paste commands in **Terminal** and in **Rhino's command line**. If a step fails, copy the message,
take a screenshot, and go on with the next one. Nothing here touches your own models: use a new, empty file.

## What you need

- A Mac with Rhino 8. Any version works; 8.22 or later is best (see step 2 if yours is older).
- Two files from the owner, both from the same CI run, saved in a new folder `almond-test` in your home folder:
  - `almondbridge-<version>-beta.1-rh8_0-mac.yak`, the Rhino plug-in (or install the beta from the Package Manager)
  - `almond_mcp-<version>-py3-none-any.whl`, the engine behind it

*For the owner:* on the pull request open **Checks → Build and verify release candidate**, download
`almond-release-candidate` and take the two files out of it. The version need not be on PyPI: step 1 makes the Mac
use the `.whl`.

## A. Install (6 minutes)

**1.** Quit Rhino. Turn off **System Settings → General → AirDrop & Handoff → AirPlay Receiver** (it uses port 5000,
which Almond needs). Then paste this in Terminal and keep the window open:

```sh
command -v uvx || brew install uv
cd ~/almond-test && ls *.yak *.whl
export V=$(ls *.yak | sed -E 's/almondbridge-(.*)-rh8.*/\1/') UV_FIND_LINKS="$PWD"
launchctl setenv UV_FIND_LINKS "$PWD"
uvx almond-mcp@$V --version
```

You should see both files, then the version number. The first run downloads for a minute.
Without Homebrew, install uv from [docs.astral.sh/uv](https://docs.astral.sh/uv/). The `launchctl` line gives the
same setting to apps started from the Dock; step 20 undoes it.

**2.** Install the plug-in:

```sh
"/Applications/Rhino 8.app/Contents/Resources/bin/yak" install "$PWD/almondbridge-$V-rh8_0-mac.yak"
```

You should see that almondbridge was installed. If the command fails or Rhino is older than 8.22, drag the `.yak` file onto
Rhino's window instead and say so.

**3.** Start Rhino **from the Dock**, not from Terminal, and open a new file in **millimetres**. Run `AlmondMCPStatus`.

You should see `Bridge:  listening on 127.0.0.1:5000`. *Unknown command* means the plug-in did not load: run the
report in step 4, send it, and stop there.

**4.** Back in Terminal, write the report to send back:

```sh
{ sw_vers; uname -m
  defaults read "/Applications/Rhino 8.app/Contents/Info" CFBundleVersion
  "/Applications/Rhino 8.app/Contents/Resources/bin/yak" list
  ls -lR ~/Library/Application\ Support/McNeel/Rhinoceros/packages/8.0/almondbridge | head -30
  ls -l ~/Library/Application\ Support/Almond/bridge.token
  ls -d ~/.local/share/Almond && echo "WRONG FOLDER"
  lsof -nP -iTCP:5000 -sTCP:LISTEN
  find "$TMPDIR/RhinoCompat" -type f -exec tail -n 60 {} +
  uvx almond-mcp@$V doctor; } > ~/Desktop/almond-report.txt 2>&1; cat ~/Desktop/almond-report.txt
```

You should see the token file as `-rw-------`, no *WRONG FOLDER*, `Rhino 8 found`, `almondbridge installed`, and
*ok* for the bridge and for its token. "Model files present 0/N" and a missing `RhinoCompat` folder are normal.

## B. Command line and scripts in Rhino (4 minutes)

**5.** Find and read (nothing changes in Rhino):

```sh
uvx almond-mcp@$V tools laser
uvx almond-mcp@$V read search_generated_assets query=chair --pick 'assets.*.asset_id'
uvx almond-mcp@$V background status
```

You should see `prepare_laser_cut` in the list, some names like `gen-office-chair-1`, and a running background Almond.
Keep the quotes: without them Terminal answers *no matches found*.

**6.** Make the test objects. This compiles a script inside Rhino:

```sh
cat > objects.cs <<'CS'
public class Script
{
    public static List<Guid> Run(RhinoDoc doc)
    {
        var ids = new List<Guid>();
        Action<double, double, double, double, double> box = (x, y, w, d, h) => ids.Add(doc.Objects.AddBrep(
            new Box(Plane.WorldXY, new Interval(x, x + w), new Interval(y, y + d), new Interval(0, h)).ToBrep()));
        box(0, 0, 120, 80, 3);
        box(200, 0, 40, 40, 30);
        var p = new[] { new Point3d(0, 3000, 0), new Point3d(0, 3000, 3000), new Point3d(6000, 3000, 3000), new Point3d(6000, 3000, 0) };
        for (int i = 0; i < 3; i++) ids.Add(doc.Objects.AddLine(p[i], p[i + 1]));
        doc.Views.Redraw();
        return ids;
    }
}
CS
uvx almond-mcp@$V edit execute_rhino_script script=@objects.cs
```

You should see `"status": "success"` and five objects in Rhino: a thin board, a block, and three lines that make a
frame. Run `_Undo` once in Rhino: all five go. Run `_Redo`: they come back.

## C. The Almond panel (6 minutes)

**7.** Run `Almond` in Rhino. A panel opens with four cards and an almond icon on its tab. Not blank, and the text is
readable in light and dark mode.

**8.** Open the models page. Thumbnails appear. Search for `chair`, open one, and turn the 3D preview with the mouse.

**9.** Use a chair's place button. Rhino asks for an insertion point, a red box follows the cursor, and **one** click
places the chair. Write down if it takes two clicks.

**10.** Drag a thumbnail into a viewport and let go. On a Mac, Rhino should then ask for the insertion point. Click,
then run `_Undo` once: only that chair goes.

**11.** Run `AlmondLibraryBrowser`. The same library opens in your web browser.

## D. Make: laser cut and 3D print (7 minutes)

**12.** Select the thin board and run `AlmondManufacture`. On **Laser cut**, press **Make sheets from Rhino
selection**. The first run can take a minute.

You should see progress on the page, then one sheet with a map of it, and new `ALMOND-LASER` layers in Rhino.

**13.** Press **Open files and cut list**. **Finder** opens a folder with DXF, SVG and `cut_list.html`. Then press
**Remove sheets from Rhino**: the sheets go and the board stays.

**14.** Select the block, open the **3D print** tab and press **Slice and preview Rhino selection**.

You should see time and filament, the printed block in Rhino, and the tool paths drawn in colour on the page. Press
play, drag the sliders, and turn the view with the mouse. Say if the drawing is empty or slow.

**15.** With nothing selected, press the button again, pick the block in Rhino and press **Enter**. While it works,
press **Esc**. Did Rhino take Enter and Esc without an extra click? You should see *Cancelled*, and Rhino still works.

## E. Structure and simulation (4 minutes)

**16.** Select the three lines, run `AlmondStructure` and press **Run native analysis**. You should see the deflected
frame in the viewport with a readable legend, and results on the page. `AlmondResults` lists the three members.

**17.** Run `AlmondEnvironment`, press **Place tutorial model**, and look through the tabs. A small model appears in
Rhino and no page is blank. No study is needed.

## F. Closing (3 minutes)

**18.** Turn AirPlay Receiver back **on** and restart Rhino. Run `AlmondMCPStatus` and
`uvx almond-mcp@$V doctor | grep -i -A2 bridge`, and send both answers. Either the bridge listens anyway, or both
name AirPlay Receiver. Set AirPlay as you had it.

**19.** Quit Rhino, then:

```sh
uvx almond-mcp@$V background stop
ls ~/Library/Application\ Support/Almond/bridge.token
```

You should see *Closed the background Almond* and, for the token, *No such file*.

**20.** Clean up, if you do not want to keep Almond:

```sh
launchctl unsetenv UV_FIND_LINKS
"/Applications/Rhino 8.app/Contents/Resources/bin/yak" uninstall almondbridge
```

## Optional: Claude Desktop (5 minutes, before step 18)

Add this to `~/Library/Application Support/Claude/claude_desktop_config.json`, with the version and the full path
that `which uvx` prints, then quit Claude with ⌘Q and reopen it:

```json
{ "mcpServers": { "Almond": { "command": "/opt/homebrew/bin/uvx", "args": ["almond-mcp@<version>", "serve", "--compact"] } } }
```

Claude lists fifteen Almond tools (compact mode). Ask it to *place a structural reference portal frame and check
it*. The frame appears in Rhino and Claude reports the result. Then remove `"serve", "--compact"`, restart Claude, and
check that the full list appears. Remove the entry when you are done.

## What to send back

1. `almond-report.txt` from your desktop.
2. This list, with *ok* or what happened instead:

| Step | Result | Step | Result |
| --- | --- | --- | --- |
| 1 uv and engine | | 11 Browser | |
| 2 Install | | 12 Laser cut | |
| 3 Plug-in loads | | 13 Finder, remove | |
| 4 Report | | 14 3D print and viewer | |
| 5 Command line | | 15 Enter and Esc | |
| 6 Script, undo, redo | | 16 Structure | |
| 7 Panel | | 17 Simulation | |
| 8 Models, 3D preview | | 18 AirPlay on | |
| 9 Place, number of clicks | | 19 Closing | |
| 10 Drag, undo | | Claude Desktop (optional) | |

3. Screenshots of the panel (steps 8, 12 and 14) and of anything wrong. For an error in Rhino, also the command
   history (`_CommandHistory`).

## For the owner: reading the result

**Must pass before a Mac package is published:** 1 to 4, 6, 7, 9, 12 to 14, 16, 19. The others can be released as
known limits if they are written in the package description. Test Apple silicon; Intel is a bonus. Push the Mac
package of the CI run that was tested, not a rebuild.

Already checked without Rhino: the `macos-bridge` job of `.github/workflows/release-candidate.yml` builds the plug-in
on a Mac, runs its folder, token, `uvx` and manufacture code on .NET 7 and .NET 10, loads the panel's page in
WKWebView, uses the command line without a `TMPDIR`, and runs the whole Python suite.

Known limits on a Mac, not faults:

- Karamba3D is Windows only. The built-in solver does the work.
- Dragging a thumbnail becomes a pick of the insertion point (step 10).
- Rhino 8 for Mac has run on .NET 7, 8 (from 8.20) and 10 (from 8.36). The plug-in is built for .NET 7, which the
  later ones load. If it does not load, the `RhinoCompat` lines of the report say why.
- Before 8.22, Rhino's `yak` command could install into the wrong folder. Dragging the file onto Rhino avoids that.
- The optional faster daylight (`almond-mcp[fast]`) has no build for Intel Macs; the normal one works.
