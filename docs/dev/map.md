# FloPy 4 development roadmap

## Milestones

### Demo

Limited set of core functionality, such as:

- object model, data model, user-facing APIs
- IO framework and ASCII file loading/writing
- constructing, running, modifying simulations

Design and implementation are provisional. Implementation may take shortcuts, e.g. components hand-written instead of generated from the DFN specification.

Release to demo participants via `pip install` from a GitHub URL.

### MVP

All core functionality. Components generated from the DFN spec. Functionality over performance/polish.

Release to initial USGS and Deltares testers via `pip install` from a GitHub URL. Begin alpha versioning.

### MMP

All core and most peripheral functionality, and may involve:

- Achieving rough feature-parity with 3.x
- Adopting features from e.g. `imod-python`
- Incorporating feedback from user testing
- Refactoring and performance optimization
- Adapting 3.x documentation and examples
- Comprehensive testing and evaluation
- Finalizing maintenance/release plans
- Finalizing MF6 version support plan

Release to a wider test audience at USGS and Deltares via `pip install` from a GitHub URL. The MMP is the final beta release; beta versioning begins before it.

Remaining work and sequencing for the MMP are tracked in [mmp-plan.md](mmp-plan.md). All active and archived design notes are indexed in [plans/README.md](plans/README.md).

### Release candidates

Integrated into the existing `flopy` repository on a `4.x` branch once MMP feedback has settled the API. Released as `flopy==4.0.0rcN` via PyPI and conda-forge. See [`replacing-flopy-mf6.md`](plans/integration/replacing-flopy-mf6.md).

### GA

Feature-parity with 3.x, promoted from the final release candidate and generally available through PyPI and conda-forge.

3.x enters maintenance-only mode for a limited time, after which support will be dropped and all effort moved to 4.x.
