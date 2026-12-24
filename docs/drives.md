# Drive formats

Drive Tunnel works on Mac drives (APFS and the older Mac OS Extended) and on ExFAT drives, which open on both Mac and Windows.

| How you use the drive | Good format |
|---|---|
| Only with Macs | APFS |
| With Macs and Windows PCs | ExFAT |
| In a camera | Format it in the camera |

**Changing a drive's format erases it.** Copy everything somewhere else and check the copy first.

ExFAT has less protection if a drive is unplugged while it is in use. Always eject it first, and keep a second copy of anything that matters.

## What is different on ExFAT

- The Mac keeps hidden files that start with `._` beside your files. Drive Tunnel leaves them out of lists, uploads and zips.
- ExFAT doesn't record when a file was last changed in any way, only the date shown in Finder. If another program changes a file, keeps it the same size and sets the old date back, Drive Tunnel can't notice before it reads the file again. Mac OS Extended can miss it too if it happens within the same second.
- It gives empty files a new number now and then, so Drive Tunnel recognizes those by their date.

Sorting with AI and putting things back are tested on all of these formats, including after the drive is ejected and plugged in again.
