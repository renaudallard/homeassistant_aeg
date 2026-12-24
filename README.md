<p align="center">
  <img src="assets/header.png" alt="AEG appliances for Home Assistant" width="640"/>
</p>

<p align="center">
  <a href="https://github.com/renaudallard/homeassistant_aeg/releases/latest">
    <img src="https://img.shields.io/github/v/release/renaudallard/homeassistant_aeg?label=version&style=flat-square&sort=semver" alt="Latest release"/>
  </a>
  <a href="https://github.com/renaudallard/homeassistant_aeg/releases">
    <img src="https://img.shields.io/github/downloads/renaudallard/homeassistant_aeg/total?style=flat-square&label=downloads" alt="Downloads"/>
  </a>
  <a href="https://github.com/renaudallard/homeassistant_aeg/actions/workflows/validate.yml">
    <img src="https://img.shields.io/github/actions/workflow/status/renaudallard/homeassistant_aeg/validate.yml?style=flat-square&label=hacs%20%2F%20hassfest" alt="Validate"/>
  </a>
  <a href="https://github.com/renaudallard/homeassistant_aeg/actions/workflows/test.yml">
    <img src="https://img.shields.io/github/actions/workflow/status/renaudallard/homeassistant_aeg/test.yml?style=flat-square&label=tests" alt="Tests"/>
  </a>
  <a href="https://www.home-assistant.io/">
    <img src="https://img.shields.io/badge/Home%20Assistant-2026.9%2B-41BDF5?logo=home-assistant&logoColor=white&style=flat-square" alt="Home Assistant"/>
  </a>
  <a href="https://hacs.xyz">
    <img src="https://img.shields.io/badge/HACS-Default-41BDF5.svg?style=flat-square" alt="HACS"/>
  </a>
  <a href="./LICENSE">
    <img src="https://img.shields.io/github/license/renaudallard/homeassistant_aeg?style=flat-square" alt="License"/>
  </a>
  <a href="https://www.paypal.me/RenaudAllard">
    <img src="https://img.shields.io/badge/PayPal-Donate-blue.svg?logo=paypal&style=flat-square" alt="PayPal"/>
  </a>
</p>

---

Home Assistant integration for **AEG and Electrolux appliances**, talking to
the Electrolux OCP cloud the way the OneApp does. Pair the appliance with the
vendor app once, then drive it from here.

**Nothing in it knows what a washing machine is.** Every appliance describes
itself, field by field, and the entities are built from that description, so a
model nobody has tried works the same way as the one this was written against.

> Unofficial. Not affiliated with, endorsed by, or supported by AEG or
> Electrolux. Targets Home Assistant **2026.9 or newer**, which itself needs
> Python 3.14.2. The domain stays `aeg`, so an entry made before Electrolux
> accounts were understood keeps working untouched.

## Highlights

- **Built from what the appliance says** — a command becomes a button, a
  settable flag a switch, a choice a select, a bounded number a number. No
  per-model tables, and no list of appliance types to keep up to date.
- **Only what it will accept** — an appliance also says what it will take right
  now. A washing machine offers START when it is ready to start and PAUSE once
  it is running, freezes its settings mid-cycle, and takes no command until
  remote control has been armed at the machine itself.
- **Live, not polled** — the cloud pushes changes over a websocket, so a cycle
  finishing shows up when it happens. Polling carries on in the background
  every ten minutes, however busy the stream is, to catch whatever a dropped
  connection or a forgetful cloud missed. A look that fails is tried again
  half a minute later rather than ten, since everything on the account is
  unavailable until one works. A look is also arranged for just after an
  appliance says it is about to finish, because the end of a cycle is the one
  thing the cloud regularly forgets to mention. A change pushed while a look
  is on its way is kept over the older answer that look brings back, and one
  that only points to where the change can be read, which the app is written
  to follow and which has not been seen here, brings on a look.
- **Kept as history** — a reading that is a number says so, which is what
  makes Home Assistant graph it and keep it. A cycle counter is added up
  rather than averaged. Nothing claims a unit an appliance has not made
  plain: a percentage of humidity, parts per million of carbon dioxide and
  micrograms of particulates are named, and a load weight is left as the
  number the machine reports.
- **Readable readings** — a duration gets a second reading written as a clock,
  and the time left to a cycle counts down by the second rather than waiting to
  be told. There is a **finishes at** timestamp beside it. A setting on a
  scale whose steps say their own numbers offers those numbers, and whatever
  the machine is complaining about arrives as one problem sensor with the
  codes.
- **Both ways in** — a password, or a one time code mailed to the account,
  which is the only way in for an account that has no password.
- **Either brand** — AEG and Electrolux are two builds of the same app in
  front of the same cloud. Which one an account was made in decides only how
  this signs in, so both are offered and the rest is identical.
- **Named for what it is** — an account listing calls every washing machine
  WM, so the device page asks the appliance separately what model it is and
  shows that, with the product number beside it.
- **Kept between starts** — a capability tree is fifty kilobytes and describes
  the model rather than what it is doing. An appliance publishes a hash of its
  own capabilities, so the tree is fetched again only when that says it is
  worth fetching. What the appliance is goes in the same place and is asked
  for once, being one answer for the life of the machine.
- **Quiet by default** — a washing machine describes about 120 fields and most
  of them are the machine talking to itself. The maintenance counters, stored
  cycles and network stack arrive as diagnostics and start disabled; fields the
  model does not have get no entity at all.
- **Settings kept apart from controls** — water hardness, the panel lock and
  the end of cycle sound are things you set once, so they sit under
  Configuration on the device page rather than among the spin speeds. One the
  appliance gives nothing to set it with, as the robot vacuum does with its
  language, is a plain reading instead.
- **Two commands it will not hand you** — an appliance describes a command
  that takes it off the account and one that wipes its network unit exactly
  the way it describes start and pause. Those two get no entity, hidden or
  otherwise. Pair and unpair in the vendor app, which is where they belong.

## Installing

Search for **AEG** in [HACS](https://hacs.xyz) and install it from there. If it
does not show up yet, add this repository as a custom repository of category
**Integration**, or copy `custom_components/aeg` into the `custom_components`
directory of your Home Assistant configuration by hand. Either way, restart,
then add **AEG** from *Settings → Devices & services*, whichever of the two
brands the account is.

The flow asks how the account signs in, because that cannot be looked up, and
takes either a password or a code sent to the address. The country picks the
server the appliances are on, so it has to be the one the account was
registered in. The brand is which app the account was made in: an account
belongs to one of the two and the other's credentials will not reach it.

Tokens are written into the config entry and renewed in the background. If they
stop working, Home Assistant asks you to sign in again rather than failing
quietly, and nothing tries the refused ones again in the meantime. A renewal
that cannot reach the cloud is only the network being down, and the stream
tries again as it would after any dropped connection. It has to be the same
account: signing in as somebody else is refused rather than quietly pointing
the entry at another household's appliances.

**Reconfigure** on the entry signs in again without waiting to be asked, which
is how to correct the country. Picking the wrong one leaves the entry talking
to a server the appliances are not on, and setting the integration up again to
fix that would cost every entity id and all the history with them.

An appliance unpaired in the vendor app stops being listed, and its device can
then be deleted from its own page. One that is still on the account cannot: it
would come back on the next look as a new device with nothing behind it. Nor
can any while the entry is not loaded, waiting to be signed in again for one,
since nothing has been listed to tell the two apart.

## What you get

| The appliance says | You get |
| --- | --- |
| a command, and the commands it takes | a button each |
| a flag it will let you set | a switch |
| a flag it only reports | a binary sensor |
| what it is complaining about | a problem binary sensor, with the codes |
| a choice, and the values it takes | a select |
| a number with a range | a number |
| a number its programmes give a range to | a number, offered while the programme gives one |
| what firmware it is running | an update entity, and whether one is in hand |
| the version its network unit is on | the firmware line on the device page |
| a mode and a target temperature at the top of its tree | a thermostat, as well as the parts |
| a length of time | a sensor in seconds, and one reading as a clock |
| a length of time it will let you set | a number in seconds, without a clock |
| how long is left | a clock counting down, and a timestamp of the finish |
| anything else it reports | a sensor |

A washing machine comes out as 69 entities with 54 of them shown: the
programme and its 34 cycles, temperature, spin speed, extra rinse, steam, time
manager, the door, and buttons for on, off, start, pause, resume, reset and
clearing the personalised cycle. Enable the rest from the device page if you
want them.

An appliance added to the account turns up on the next look, which loads the
entry again to read what the new one can do.

The newer air conditioner keeps its mode and target temperature under a group
of its own and names them differently, so it gets those as a select and a
number but no thermostat.

The newer air conditioner, the purifier and the robot vacuum are built on a
newer data model, which they declare in their capability tree, and the app
sends them each command as a list under `commands`. They get theirs that way
too. That shape is read from the app and from another integration that does
the same; it has not been tried here against one of those appliances.

An appliance the cloud will not describe does not take the rest of the account
down with it. One described before carries on with what it said then, and is
asked again on the next start. One never described is left with only its
connection sensor and firmware until the integration is loaded again, and a
warning in the log says so; any entities it already had stay registered,
unavailable, rather than being removed. When the cloud is merely unreachable, the whole
entry is set up again later instead, the way Home Assistant retries any
integration.

The device is named for the model it was sold as, with the product number from
its rating plate beside it. The account listing does not carry either: it gives
the kind of thing an appliance is, so a house of AEG washing machines is a
house of appliances all called WM. Each one is asked what it is once and
remembered. An appliance the cloud will not answer for keeps the type from the
listing, which is where it stood before, and is asked again on the next start.

The firmware on the device page is the network unit's, which is the one an
update is about, so it says the same thing as the update entity rather than a
second version that disagrees with it.

A capability tree covers a range of models, so it describes fields a given
machine does not have. Those get no entity, and one left over from an earlier
version is taken away, but only once the appliance has been reachable and has
never reported the field. An appliance that is asleep or quiet keeps
everything it has, and so does one the account left out of a listing, along
with the record of what it has been seen reporting. A field it has gone quiet
about reads unavailable, even across a restart, and comes back as soon as it
is mentioned again. A field it reports for the first time after a start loads
the entry again once, so that it gets its entity without waiting for a
restart.

Every appliance also gets a **connection** binary sensor, which is where a
machine going quiet shows up. When the cloud stops calling an appliance
reachable, what it last said stays readable, so a wash can be looked at
afterwards; `binary_sensor.<appliance>_connection` is what says the machine has
gone, rather than every other entity saying it at once. Controls do go unavailable,
since there is nothing to set on an appliance that cannot be reached. The
stream says when an appliance goes and when it comes back, and both are taken
as they arrive rather than at the next look.

Eight details worth knowing, because they look like faults and are not:

- **The command buttons are unavailable until remote control is armed** at the
  machine. A washer reporting `NOT_SAFETY_RELEVANT_ENABLED` will not take a
  remote start, and the app greys the same buttons out. They also go
  unavailable wherever the appliance says it will take no command at all, as an
  oven does while it is waiting out a delayed start.
- **Water hardness, the softener mode and the end of cycle sound go
  read-only** while a cycle is running, delayed, paused or has just ended.
  That is the appliance's own rule.
- **Steam and stain go read-only below forty degrees**, on a cold wash
  included. That is the appliance's own rule as well.
- **A select offers fewer choices in some states than in others.** An air
  conditioner drops TURBO from its fan speeds in its automatic and fan only
  modes, so the list shrinks with the mode. Whatever it is set to now stays
  on the list either way. The thermostat gathering the same fields up offers
  the same choices, and shows no target temperature in a mode that takes
  none, as two air conditioners do while only the fan runs. A target set
  together with a mode is checked against that mode and sent after it, and
  a fraction sent is rounded to a step the appliance takes and kept within its
  range, so 72 °F goes to an air conditioner as 22 °C rather than 22.22. A
  whole number goes as it was asked for.
- **The programme decides what the rest of the wash will take.** A washing
  machine offers six spin speeds on one programme and three on another, and
  the eco programme fixes the temperature at forty, so the temperature control
  goes unavailable while it is selected. That is the appliance's own rule,
  written into the programme rather than into the field, and picking another
  programme hands the control back.
- **An oven can give its target temperature a range only under each
  programme.** The app reads it from the selected programme alone, so the
  number takes that programme's range, and goes unavailable on a programme
  that gives none, where the app shows no temperature either.
- **An appliance can report a temperature twice**, once in each scale, and it
  writes the scale into the field name. Both are read on the scale they are
  on, so two readings that look like the same room temperature under different
  names are the same reading, and agree once Home Assistant has converted them.
- **The newer air conditioner and the purifier set their timers in whole
  hours.** They take half hours up to ten hours and whole hours from eleven,
  and Home Assistant offers one step for the whole range, so every whole hour
  is offered and the half hours are left to the app.
- **A stop time that is not set reads unknown.** The appliance says -1 for
  it, which is outside what the control takes, so clearing one that has been
  set is left to the app. A reading that is a figure reads unknown too while
  the appliance gives a word for it instead, as the shortest finishing time
  can say `INVALID_OR_NOT_SET_TIME`, and so does a length of time below zero,
  which is how an idle washer reports the time left.

The clock counting down cannot drift from what the appliance says, because
every figure that arrives replaces the one being counted from: pick a shorter
programme and it is on the new time as soon as the cloud mentions it. It only
counts down while the appliance says it is running: a washing machine that has
finished puts the length of the programme it is set to back where the time
left was, and counting that down would show a wash nobody has started. It writes
a state every second while a cycle runs, so exclude
`sensor.*_time_to_end_formatted` from the recorder if that history is not worth
keeping. The finishes at timestamp says the same thing and writes nothing
between updates.

Whichever field is counting down is also what says when to look again. Once
a minute or less is left, one look is arranged for seventy seconds later and
no more are until it has been taken, so a machine counting in seconds does not
book sixty of them on its way to zero. That is there because the cloud goes on
pushing the door and the connection while saying nothing about the wash, and
the stream working is exactly what makes polling ease off to ten minutes: the
moment it matters most is the moment the account is otherwise asked least
often.

A few fields are drawn by what they say rather than by what they are called:
the door looks open when it is open, the lock looks undone when it is undone,
a remote control the appliance is refusing looks refused, the connection shows
whether the appliance is still there, and the machine shows what it is up to. The same field is not spelled the same way twice
across the models, so a washing machine saying END_OF_CYCLE and a robot vacuum
saying endOfCycle are read as the same thing. Everything else gets a picture
guessed from its name, which costs a wrong picture rather than a wrong reading
when it guesses wrong, and a reading nobody anticipated falls back to that
guess.

A value that is a name and a number is a step in a scale, and a setting whose
values all say their own number is offered as those numbers. The appliance still
hears the name it uses.

The entity names are translated into nine languages, apart from the clocks
written beside a length of time and the command buttons, which are named after
the field and the command they come from, and the fields nobody has named yet,
which are named after where they sit in the tree. The words an appliance answers with
are not translated. A door reads OPEN and a wash that has finished reads
END_OF_CYCLE in every one of them, because a translated state has to be
written in lower case and these appliances shout. Renaming them to fit would
take every automation reading them along.

A field that names some of its steps and numbers the rest keeps the words it
uses for all of them. Water hardness is seven steps with the first three named,
and the cloud hands values over in alphabetical order, so they arrive as HARD,
MEDIUM, SOFT and nothing in them says which is the first step. Numbering them
off the order they came in would offer the hardest setting as one of seven.

## The dashboard cards

An appliance is easier to work from one card than from a list of entities, so
the integration ships a dashboard card for each kind it knows, laid out the
way the AEG app lays that appliance out. They come with the integration and
are added to the dashboard's own list of resources for you, so there is
nothing to host or register by hand. A card added while a dashboard is open
turns up in the card picker once the page is reloaded, so reload the browser
once after installing or upgrading.

    type: custom:aeg-washer-card
    type: custom:aeg-oven-card
    type: custom:aeg-air-conditioner-card
    type: custom:aeg-air-purifier-card

Each one has what the appliance is doing across the top, the controls that
matter most to that kind of appliance under it, and the rest of its settings
after them: a picker for each choice, a chip for each option and for each
setting that is only on or off, and a slider for a number it lets you set,
such as a timer.

- **The washing machine card** shows the state, the phase of the wash, the
  time left and when it will finish, then the programme on a card of its own,
  the wash settings, the power and the panel lock, one button that starts,
  pauses or resumes, and a stop.
- **The oven card** shows the state, how long it has been running and whether
  the food probe is in, then the programme, the temperature and the food probe
  target on steppers, and the same start and stop.
- **The air conditioner card** shows the state and the room temperature, then
  the target temperature on a stepper, the modes and the fan speeds as rows of
  chips, and a button that turns it on and off. It works the same for the
  older models and for the one that writes its fields in a group of its own.
- **The air purifier card** shows the state, PM2.5 and what is left of the
  filter, then the modes and the fan speeds as rows of chips, and the same on
  and off button.

A stepper shows each press at once and sends only once the presses stop, so
three presses are one command and the appliance gets the temperature asked
for. It goes back to what the appliance reports if that has not caught up
within ten seconds.

The appliance decides what it will take, and the card follows it. A setting
it will not take right now is greyed out, as a washer's temperature is on the
eco programme, and so is a button for a command it will not accept. A warning
across the top says so when the door is open, when remote control has not
been armed at the appliance, which is why the buttons are greyed out, when it
reports an alert, when an air conditioner wants its filter seen to, and when
an oven's steam tank is empty.

The values are shown in a readable form: 1400_RPM reads as 1400 rpm,
COTTON_PR_ECO40-60 as Eco40-60 and fanOnly as Fan only, and a list of speeds
is put in the order they run at rather than left alphabetical, which puts 1000
before 400 and a high fan before a low one. The appliance is still sent its
own words. What configures the appliance rather than works it, like water
hardness or the display brightness, stays off the card, on the device page.

Add one from the dashboard's card picker, where a small form lets you choose
the appliance and give the card a heading. With only one of that kind on the
system it is chosen for you and even that is not needed. Where there is more
than one, set which:

    type: custom:aeg-washer-card
    device: <the washing machine's device id>
    name: Cellar washer

Each card finds its controls by their translation key, which is the same in
every language. The few entities whose names are not translated are found by
the end of their entity id instead: the command buttons, and the mode of an
air conditioner or a purifier. Renaming the entity id of one of those takes it
off the card.

The washing machine card was drawn against the washing machine the tests
load. The other three were drawn against the capability trees the AEG app
carries for those appliances and have not been tried on a real one. There is
no card for the robot vacuum: its capability tree has no command to start,
pause or dock it with, so a card would have nothing to drive it by.

## Reporting a problem

The device page offers to download diagnostics, and that is the one to send:
it carries every field that appliance describes, as the integration read it
rather than the raw tree, so values the tree marks disabled are left out. It
also says what model it says it is, what it is reporting, what it will accept
right now and the rules that decide it, which fields it has ever been seen
reporting, and whether the stream is carrying the updates or polling is. The integration entry offers
the same thing for every appliance on the account at once, which is worth
having only when the trouble is with the account rather than with a machine.

Both are redacted the same way the logs are, so tokens, keys, cookies, the
address on the account, the appliance's own identifier, and the name and
hardware address of the network it is on are replaced: text by a note of its
length, and a number or anything else by a plain mark that it was hidden.
Where the log has to say which appliance it means, it gives a few characters
of a hash of the id rather than the id, which runs the serial and network
address together. What kind of
appliance it is, what it is doing, and the codes for whatever it is
complaining about all stay readable.

For a model this has never seen, that download is the one thing a report cannot
do without.

## When the controls go unavailable

An appliance that the cloud has stopped hearing from cannot be set to anything,
so every control on it goes unavailable. Readings stay, holding whatever it
last said. The **connection** binary sensor says which it is.

An appliance talks to the cloud itself, over MQTT on **port 8883**, not through
Home Assistant. A firewall that blocks outbound 8883 takes the appliance off
the network without anything on the Home Assistant side looking wrong, and
every control goes unavailable while the integration carries on talking to the
cloud quite happily. Check the connection sensor first, and the appliance's own
network settings after that.

A command the cloud turns down, or never gets, comes back as an error saying
so, with the status the cloud answered with, rather than as an unexpected
exception in the log.

## How the login works

Signing in takes two services, and the order matters. Every step below is the
same for both brands: only the client id, its secret and the API key differ,
and those come from whichever build of the app the account was made in.

1. `POST /one-account-authorization/api/v1/token` with a **client credentials**
   grant authorises the application itself. The lookup in the next step is not
   anonymous, so nothing works without this. It is the only call carrying the
   client secret.
2. `GET /one-account-user/api/v1/identity-providers`, carrying that token, says
   which Gigya tenant the account belongs to and which regional endpoint its
   appliances live behind. Nothing about the region is hardcoded.
3. Gigya authenticates the user, by password or by mailed code, and
   `accounts.getJWT` mints a JWT for the session. That call is signed with
   HMAC-SHA1 over the session secret.
4. `POST /one-account-authorization/api/v1/token` trades the JWT for an access
   token and a refresh token, **against the regional endpoint** rather than the
   global one. Its country header comes from the country claim inside the JWT,
   which is what that field is asked of Gigya for.

The app posts steps 1 and 4 to **v2** of the token endpoint with snake_case
field names. That answers 400 here, so v1 with the camelCase names the rest of
the API uses is what this sends, in the request and reading the reply.

The refresh token rotates on every renewal, so whatever holds it has to write
the new one back; the client reports each new pair through a listener for that
reason. Renewing a token that was issued moments earlier is refused with a 429,
which is not a failure while the token in hand still works, so it is kept. A
renewal under way when the entry is unloaded goes on, and loading the entry again
or stopping Home Assistant waits for it, so the next start reads the new pair
rather than the one it has just spent. That can hold up a reload or a stop for as
long as the cloud takes to answer, thirty seconds at most. The client that is
going away starts no other renewal. Signing in again while one is under way keeps
the new sign in, and what the renewal brings back is dropped.

## Branding

The icons are AEG's, the domain being `aeg` and this having started as an AEG
integration. An Electrolux account gets the same ones.

`custom_components/aeg/brand/` holds the four PNGs that home-assistant/brands
expects under `custom_integrations/aeg/`, ready to copy into a fork of that
repository. Home Assistant has served them from there itself since 2026.3, and
prefers them to anything on the brands CDN. The HACS panel does not read them:
it asks the CDN directly, and shows a logo here only because Electrolux put one
under `aeg` when they added their own brand icons. `assets/` holds the
repository banner and the favicons.

They all come from the AEG application icon and are regenerated by
`tools/make_icons.py`, which needs Pillow. The source is 240 pixels square, so
the 256 and 512 pixel icons and the larger logo are upscales, the 512 pixel
icon the softest of them. The banner is
not a crop, since there is no 4:1 image to cut: it rebuilds the gradient at
banner size and lays the wordmark over it.

The AEG name and logo belong to AEG. They are here to identify the appliances
this integration talks to, the same way every other manufacturer logo appears
in home-assistant/brands.

## Development

    ruff check .
    ruff format --check .
    mypy custom_components/ tests/ tools/
    pytest tests/

`aiohttp` is the only runtime dependency, and Home Assistant ships it. The
checks need `homeassistant` and `pytest-homeassistant-custom-component`, and
`tools/make_icons.py` needs Pillow. None of those are needed to run the
integration. The decompiled app and the scratch work live in `tmp/`, which is
not tracked, as is the app package itself.

The dashboard cards are one JavaScript file under
`custom_components/aeg/www`, with no build step, so that what they have in
common is written once. The suite checks that it is served and registered,
not what it draws, so a change to it wants a look on a real dashboard.

The tests load a real washing machine, dumped from an account with the
identifiers removed, and check what comes out of it. The config flow tests
drive the real Home Assistant flow machinery, so they cover which step follows
which, what lands in the config entry, and which message a failure puts on the
form.

Nothing in them touches the network. The cloud is stood in for wherever it is
talked to: the calls, the connection it pushes changes over, and the two
classes the config flow signs in through.

**Validate** runs HACS validation and hassfest on every push, on any branch.
**Tests** runs the lint, the type check and the suite, but only on `main` and
on pull requests, so a push to a branch with no pull request open runs
Validate alone and a green tick there is not the whole set of checks.

Neither HACS validation nor hassfest runs locally. hassfest reads a good deal
more than the manifest: the strings, the translations and any icons file are
all held to rules of its own, so that workflow is the first sign of anything
it covers.

A third, **Autorelease**, runs only when the version in the manifest changes.
It holds the release back on the same three checks, then tags the commit,
writes the release with the notes running from the tag before it, and puts a
zip of `custom_components/aeg` on it. Releasing is therefore a matter of
bumping the version and pushing. A release written by hand before the workflow
gets there keeps its own notes and is only given the zip, which is how a
release worth writing up properly still gets one. Started by hand, it releases
only from main, and a version that is tagged already gets its zip built from
the tag rather than from whatever main has become since.

### The names, the icons and the translations

`tools/make_names.py` works out which platforms each named field turns up on,
from every capability tree to hand, and writes both the table at the bottom of
`names.py` and the entity text in `strings.json`. Run it after adding a name.

Most of those trees are the ones the app ships, which live in `tmp/base` and
are not in the repository, so a fresh checkout has only the two the tests use.
It refuses to write anything when the trees to hand say nothing about a field
that is already named and placed, rather than quietly dropping two thirds of
the entity text and every translation of it.

`icons.py` holds both halves of the pictures: the guess from a field's name,
and the table of fields worth drawing by what they are reading. The second is
a property on the entity rather than the `icons.json` Home Assistant also
takes, because hassfest will only validate a reading written in lower case and
these appliances shout: a door answers OPEN and a state answers END_OF_CYCLE.
Home Assistant itself serves either happily, so this is a rule of the
validator rather than of the thing being validated, and asking the entity is
the way round that has neither the casing rule nor a second file to keep in
step.

`tools/make_translations.py` writes every language file from
`tools/translations.json`, which holds what each English string says in each
language. The words are data rather than code, so translating does not mean
reading Python. It reports anything it had no words for and leaves that in
English.

### Checking a login by hand

`tools/check_login.py` walks the whole login against a real account, from the
provider lookup through to reading an appliance capability tree, and says which
step fails and why. Press enter at the password prompt to take the mailed code
path instead.

    python tools/check_login.py you@example.com BE
    python tools/check_login.py you@example.com BE --brand electrolux
    python tools/check_login.py you@example.com BE --dump tmp/appliances

It logs every request and every answer. Everything that says who you are or
which machine is yours is replaced by a note of how long it was, in bodies, in
headers and in paths alike: tokens, keys, codes, the session cookies the
identity service sets, the address, the name and town on the account, and the
appliance ids. Its own progress lines show the first four characters of the
Gigya id and of each appliance id, enough to tell them apart and no more. What
kind of appliance it is and what it is doing stay readable, because a log
without those is not worth keeping. That makes the output safe to paste into a
bug report. Pass `-q` to log only failures.

`--dump` writes what each appliance is, its capability tree and its reported
state out as JSON, redacted the same way, in files named after the model, with
a number after it for a second machine of the same one. That is what the entity
mapping is built against.
