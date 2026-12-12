## MODIFIED Requirements

### Requirement: Each THR image has its own patch manifest
The THR fix SHALL be generated from one of QIDI's THR images with that image's own patch manifest: `02.02.01.08` for the Max 4, Plus 5, and Q2, versioned `02.02.01.08-valve-oil.1`, or `02.02.01.09` for the Smart 5, versioned `02.02.01.09-valve-oil.1`.

#### Scenario: Smart 5 THR image
- **WHEN** QIDI's Smart 5 `02.02.01.09` THR image is patched with the Smart 5 manifest
- **THEN** the result reports `02.02.01.09-valve-oil.1` and differs from QIDI's image only in the FIFO correction and the version

#### Scenario: Q2 THR image
- **WHEN** a Q2 on firmware `01.01.03.04`, whose package carries the same `02.02.01.08` THR image as the Max 4's, has its THR brought to its pinned image
- **THEN** the pinned image is the `02.02.01.08-valve-oil.1` build from `max4-thr-valve-oil-v1.json`
