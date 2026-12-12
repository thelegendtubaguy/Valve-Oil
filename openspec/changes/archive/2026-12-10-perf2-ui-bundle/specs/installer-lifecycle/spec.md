## MODIFIED Requirements

### Requirement: Package-built Valve Oil UI
Normal install and update SHALL serve the package's Valve Oil UI build as the Fluidd nginx site's root page and at `/valve-oil/`, with the package Fluidd at `/fluidd/`, independently of optional OS optimization policy. The release bundle builder SHALL build it from the repository's `ui/` source for the package version and pin the archive's checksum in the bundled manifest; the installer verifies, extracts, marks, replaces, and removes it under the same rules as the package-built Fluidd.

#### Scenario: The release bundle carries a pinned build
- **WHEN** the release bundle is built
- **THEN** the builder builds Valve Oil UI from source with the package version, archives it with sorted entries and fixed timestamps and permissions, and records the archive's checksum in the bundled manifest
- **AND** the bundle build fails when Node.js or npm is unavailable or the UI build fails

#### Scenario: The build is the site's root page
- **WHEN** install or update runs with the build in the package, the build directory free or package-owned, and a recognized Fluidd nginx site that serves the package Fluidd
- **THEN** the build is extracted, verified against the pinned checksum, and marked as package-owned before the nginx site serves it, in the same guarded change as the package Fluidd and printer-screen route
- **AND** the site's root and `/valve-oil/` serve the build's files, `/valve-oil` redirects to `/valve-oil/`, and the build's page and `version.json` are served with caching disabled at both
- **AND** `/fluidd/` serves the package Fluidd with its page uncached, and `/fluidd` redirects to `/fluidd/`
- **AND** a site an earlier package version patched to serve the package Fluidd at its root, with or without Valve Oil UI at `/valve-oil/`, is updated in place to the same site an install makes

#### Scenario: Content-named files stay in browsers
- **WHEN** a browser requests a file in Valve Oil UI's `assets/` folder at the root or `/valve-oil/`, or in the package Fluidd's at `/fluidd/`
- **THEN** a file the build has is served with a one-year immutable cache
- **AND** a file the build doesn't have is answered as not found, never with a page

#### Scenario: A release that doesn't change Valve Oil UI
- **WHEN** a release's Valve Oil UI source is unchanged apart from the package version
- **THEN** its build names every file in `assets/` as the previous build did, so browsers keep them

#### Scenario: A tab left open across an update
- **WHEN** a Valve Oil UI tab loaded before an update opens a screen whose files the new build no longer has
- **THEN** the tab reloads onto the new build, at most once for each version
- **AND** when reloading can't help, that screen says it couldn't be shown and offers Reload, and the rest of the page keeps working

#### Scenario: A browser that kept Fluidd's service worker reaches Valve Oil UI
- **WHEN** a browser that registered Fluidd's service worker at the site's root opens the root after update
- **THEN** that service worker is replaced by one that unregisters itself and reloads the pages it controlled, so the tab shows Valve Oil UI without a manual reload or clearing site data

#### Scenario: Nginx never serves a directory the package does not own
- **WHEN** the package has no Valve Oil UI build, or the build directory is not the current package build
- **THEN** the nginx site serves the package Fluidd at its root and has no Valve Oil UI or `/fluidd/` routes, and routes added by an earlier run are removed in place
- **AND** an existing directory without the package marker is left unchanged and the outcome is recorded without failing other host operations

#### Scenario: Restoration removes Valve Oil UI
- **WHEN** uninstall runs
- **THEN** the unchanged nginx site is restored before the build is removed
- **AND** the build is removed only while it carries the package marker and nginx no longer serves it; otherwise it is preserved and reported
