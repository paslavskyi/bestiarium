# Installation independence (DEC-018)

Bestiarium does not know the home it runs in. The integrations are built for
any installation; what belongs to one home comes from that home's
configuration.

## The rule

The code and the default values of Bestiarium hold no knowledge of a
particular installation:

- **no entity ids, no names** of devices, rooms or zones;
- **no wiring or topology** of a home: which relays there are, an automatic
  transfer switch, how the sources of power are connected;
- **no dependence on the home's own configuration**: its template sensors,
  helpers or the names of its modes;
- **no thresholds or numbers fitted to one home's devices** as defaults.

Values general for a kind of device are allowed: the minimum power of an air
conditioner, the power of a large heater, the time a compressor needs between
two starts.

## Where a home's knowledge goes

Everything about one home is set by the configuration of the installation:

- the integration's forms (config, options, reconfigure, subentry flows);
- the settings of a card;
- the configuration of Home Assistant (automations, scripts, helpers).

## Documentation and the test stand

- The documentation may give the owner's home as an example, marked as an
  example.
- The test stand (`bestiarium_mock`, `scripts/stand/`) may reproduce the
  owner's home as an example; the code of the integrations does not depend on
  it.

## Known violation

The power flow card of `bestiarium_mode/frontend` knows the home's relays and
their wiring. It is a task of its own.

## Deviations

A deviation from this rule is a product decision: ask for it in the plan.
