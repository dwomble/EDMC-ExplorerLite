# EDMC-ExplorerLite Changelog

## v2.1.0 2026-12-11

### New Features

* Prediction filtering based on galactic region using data from [Canonn Bioforge](https://bioforge.canonn.tech/). (Thanks [dmarcuse](https://github.com/dmarcuse))
* Configurable probability filtering. If enabled it will filter out some less-likely predictions based on your preference setting and a combination of their value and their probability.
* Plugin reordering from `th` library
* Option to auto-install pre-releases

### Changes

* Improved notifications colours for dark mode

## v2.0.1 2026-10-19

### Bug Fixes

* Fix issue with missing `difflib` python library

## v2.0.0 2026-10-16

### New Features

* A second radar overlay option to show minimum scan distance as a circle around the location of the biological for each scan or waypoint
* Added option for a radar sweep (just for fun)
* Added sort order options for body name, distance, and estimated value
* Added option for surface mining predictions of commodities and materials
* Created a logo and icon for ExplorerLite

### Changes

* Adjusted species colors to make them more visible
* Added colors for biologicals that don't have a color variant but whose species indicates their color
* Tidied up the preferences and added tooltips for more detail
* Collapsed view includes icon as well as estimate of total unredeemed Cartography and Exobiology credits
* Show/hide is now adaptive dependent on the presence of a DSS scanner in your current ship
* Tidied preferences frame

### Bug Fixes

* An error where braintrees weren't being properly recorded
* Fixed length and height of summary overlay
* An error where Explorer didn't remember the last DSSed body over a restart
* Removed broken badge in README.md

## v1.1.0 2026-09-15

### New Features

* Radar overlay uses a proper circle which looks so so much better (thanks to [SweetJonnySauce](https://github.com/SweetJonnySauce))
* Added notices feature from PluginLib

### Changes

* Changed bio scan progress icon from blue square to species-color square in the radar
* Species scan count now at the beginning of the line to make it easier to see in the overlay

### Bug Fixes

* Cartography estimate was including bodies that weren't actually DSSed
* Stopped bio list being truncated in the overlay

## v1.0.0 2026-08-24

First release
