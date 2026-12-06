# Method card: Measuring on images (frames and measuring tools)

## Purpose

Turns points picked on a frame of a photograph or video into observations with uncertainty: bearings from the camera axis (for M1), skyline angles (for M3), shadow directions and length ratios (for M2), and a stated capture time (for M2). It does not establish that the picture is authentic or unedited, or that the right object was picked.

## Method version

1.0.0 (Phase 5, version 0.7.0).

## Model

1. **Frames.** ffprobe lists every frame with its presentation time and key-frame flag; ffmpeg extracts a chosen frame (by number, decoding up to it) as PNG. Both run as separate programs on a working copy. A frame stored in a case is a derivative of the media with the tool record and the frame time.
2. **Pinhole camera.** A pixel (x, y) lies in direction (x - cx, cy - y, f) from the camera, with x to the right, y down and f the focal length in pixels, from a stated focal length and sensor width, a stated focal length in pixels, or a horizontal field of view. Distortion is recorded, not corrected: a frame with stated distortion is refused until undistorted.
3. **Tools.** Bearing: atan2(x - cx, f). Skyline point: the pixel's ray rotated by the stated pitch (no roll), giving azimuth from the axis and elevation. Shadow direction: the azimuth of the segment from base to tip in a north-up overhead image rotated by the stated up direction. Length ratio: the ratio of two segment lengths in the same plane.
4. **Records.** A measurement set (the frame, the lens, the picks and the observations) is a derivative of the frame. A file downloaded from the interface is recorded only after every observation is recomputed from its picks and found identical.

## Assumptions

- The frame is undistorted and its principal point is the image centre unless stated.
- Pixel uncertainty reflects how well the feature can be located, including blur and compression.
- For overhead images the up direction is known within its stated uncertainty; for ratios the reference lies in the same plane as the shadow.

## Inputs

A media object in a case (or an opened file in the interface), a frame number, a lens (and its uncertainty), and per pick the pixel coordinates and their uncertainty, with names (point, object or skyline profile).

## Outputs

Observation drafts in the project's record form, with decimal strings: `bearing` (image axes), `elevation_angle` (image axes, with `azimuth_sigma_deg` and `pitch_sigma_deg`), `shadow_azimuth` (true north), `shadow_length` (ratio), `event_time` (UTC).

## Uncertainty treatment

Pixel, focal length, up-direction and reference-length uncertainties are propagated to each result by its derivative (central differences), which is accurate while the uncertainties are small against the quantities measured. The pitch uncertainty of a skyline is shared by all its points, so it is recorded with each point rather than added to each point's own uncertainty; M3 integrates it once.

## Known failure modes

- Lens distortion left uncorrected bends bearings near the edges of wide-angle images.
- A camera with roll invalidates skyline elevations.
- Picking the wrong landmark is a gross error the tools cannot detect.
- A frame re-encoded by another ffmpeg version may differ in its bytes; a measurement file is therefore recorded against the frame stored in the case, and its observations are recomputed rather than trusted.

## Validation evidence

T-MEDIA-001: frame index and frame-accurate extraction of synthetic video, stills as one-frame media, frames recorded as derivatives. T-SAFE-001: previews blurred by default and revealing logged as a view. T-MEDIA-002: each tool against geometry worked by hand, uncertainty propagation against a direct calculation, refusals. T-MEDIA-003: measurement sets recorded against frames; downloaded files recomputed and an edited file refused. T-UI-006: the measuring page blurs by default, measures by clicking and downloads a file. T-EXIT-001: images drawn from a hidden truth, measured from their pixels, located by M1, M2 and M3 together.

## Sound and synchronisation (Phase 6)

Sound is decoded by ffmpeg in an isolated worker at a stated rate, mono, keeping the file's timestamps, so that the first sample is at the sound stream's start time and onset times agree with frame times (one finding: trimming without kept timestamps put segment times off by the stream's start delay). Onsets are proposed where the energy of the last 2 ms exceeds ten times that of the previous 250 ms, with an uncertainty of at least 1 ms, and confirmed by the investigator. Offsets between recordings come from PHAT-weighted cross-correlation over a chosen span; the uncertainty is the scatter of offsets over eight parts of the span divided by the square root of their number, and a second peak above 0.6 of the first (weighted) or 0.8 (plain) is reported as ambiguous. Event and synchronisation files from the interface are recorded only if their observations recompute identically; synchronisations are cross-correlated again on the case's own copies. Evidence: T-AUDIO-001, T-AUDIO-002, T-SYNC-001, T-SYNC-002, T-UI-007.

## Change history

- 2026-12-05: Created with Phase 5 (version 0.7.0).
- 2026-12-05: Sound view, event marking and synchronisation added (Phase 6, version 0.8.0).
