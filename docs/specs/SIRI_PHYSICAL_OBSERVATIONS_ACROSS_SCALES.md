# SIRI — Learning from physical observations across scales

Sovereign Intelligence Research Initiative · Community research synopsis · December 8, 2026

SIRI’s open models should learn to answer a question that a person or robot can test in the physical world. **What changed, where and when did it change, and what independent observation would tell us whether our explanation is right?** A community can investigate the same question with different instruments. What members share is a way to describe measurements, make predictions and check outcomes.

## What the community can observe

Inputs can include electric and magnetic fields, radio signals, visible and infrared light, sound, pressure, force, vibration, motion, position, temperature, heat flow, chemical composition, humidity, fluid flow, gravity and particle detections. Images, instrument logs and human accounts can add context. Keep the underlying physical quantity visible. Sound can be measured as pressure variation. A thermal image records infrared radiation from which temperature may be estimated. Two data products may trace back to one observation.

| Question | What travels with an observation |
|---|---|
| What was measured? | The object or material, physical quantity, value and units, instrument and method. Identify direct readings and values derived from them. |
| Where and when? | The sensor’s position and orientation, the point or volume observed, the coordinate frame, the time interval sampled and the uncertainty in position and timing. Record when the result became available as a separate time. |
| How did it change? | Record the sampling rate of the instrument and the magnitude of the physical change relative to a baseline. For repeating signals, retain frequency, amplitude and relative phase when relevant. For a single event, retain onset, duration and peak. For a slow process, retain trend and rate of change. |
| How reliable is it for this question? | Calibration and operating conditions, background noise in the relevant frequency band, possible bias or drift, gaps or saturation, and the source records and transformations used. A missing calibration can be recorded as unknown. |

The OGC SensorThings standard provides an existing vocabulary for observations and their times. ROS tf2 provides a robotics implementation for relating moving coordinate frames at the time of a reading. [OGC SensorThings](https://docs.ogc.org/is/18-088/18-088.html) · [ROS tf2](https://index.ros.org/p/tf2/)

## Relating one scale to another

Choose the observation window to suit the process. Motor vibration may need several cycles in a short window. A temperature trend may need minutes. A regional water balance may need a season. Compare signals in a common frame where the question calls for it, allowing for clock error, travel time and sensor lag. Preserve the original resolution. A daily average can describe a day while leaving the timing of an individual event unresolved. [NIST on spectra and sampling](https://www.nist.gov/publications/fast-fourier-transform-experimentalists-part-i-concepts)

A particle detector event and a satellite map can both enter the network at their native scales. Connecting scales requires a physical relationship or aggregation that can be checked. For instance, a tidal model links the gravity of the Moon and Sun to a prediction of water level that a coastal community can test at its own gauge. Participants can also work directly with public particle-detector and Earth-observation records. [NOAA on tides](https://oceanservice.noaa.gov/facts/tides.html) · [CERN Open Data](https://opendata.cern.ch/) · [NASA Earthdata Search](https://search.earthdata.nasa.gov/)

## Truth, trust and learning

**Truth** asks how well the observations support a specific claim. **Trust** asks how reliably the instrument, contributor and processing method have reported comparable observations under comparable conditions. Repetition helps estimate random variation. A shared calibration bias can persist through many repetitions. A weak vibration may be irrelevant to measuring water delivery yet informative about bearing wear. Keep the source and uncertainty of each signal so the model can reconsider its weight as the question changes. [NIST on combined measurement uncertainty](https://www.nist.gov/pml/nist-technical-note-1297/nist-tn-1297-5-combined-standard-uncertainty)

The model combines observations to estimate a physical state, predicts what another instrument should register after an action, and commits its prediction before the outcome is revealed. Comparing predictions with independent outcomes teaches it when agreement is informative, when several channels share one error, and when another measurement would settle the question.

## A first community robotics experiment

Ask whether a small irrigation pump delivered **one litre or more at a named outlet within 30 seconds**. A member’s phone can record the motor sound. A pressure reading can contribute when a gauge is available. Align them to the start event and their respective locations. The model records its prediction, confidence and evidence before a second participant reveals the amount collected in a graduated container. If the uncertainty in that reading spans the one-litre threshold, the trial remains unresolved. These trials reveal when motor sound predicts delivery and when it only indicates that the motor ran.

The robot’s state machine enforces the evidence and freshness rules for marking delivery verified. When evidence is insufficient, it records the outcome as unresolved and can request another observation. Time-sensitive control uses timely local measurements. The standing community compute pool can replay completed trials and train candidate open models as devices become available. Members choose which observations and derived features they contribute.

Judge a candidate on previously unseen pumps or sites against independently measured volumes. Compare error rates, confidence calibration and how often each model can give an answer. The same method can test whether a gripper lifted a part or whether a room reached its target temperature. Each industry supplies the physical outcome that counts as success.
