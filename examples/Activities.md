---
# Copy this note into your vault (RULES_FILE) and edit the rules.
# A watch activity takes the tag of the first rule that matches. A rule may test
#   type         the Intervals/Garmin activity type (Run, Ride, Walk, WeightTraining, Other, Sleep, ...)
#   name         the activity name in Garmin Connect
#   description  its notes
#   profile      the watch profile it was recorded with (from the FIT file)
# as case-insensitive regexes, plus min / max (minutes), weekday (list, or a regex)
# and hour ("7-9", "22-6", or a list). {name}, {type} and {type_lower} can be used in tag and text.
garmin_rules:
  - {type: Sleep, name: Nap, tag: sleep/nap}
  - {type: Sleep, tag: sleep}
  - {type: "Run|Ride|Swim|Hike|WeightTraining|Workout|Yoga", tag: "exercise/{type_lower}"}
  - {type: Walk, hour: "7-9", weekday: [Mon, Tue, Wed, Thu, Fri], tag: commute, text: Walk to work}
  - {type: Walk, min: 20, tag: exercise/walk}
  - {profile: "^Study", tag: study, text: "{name}"}
  - {name: "meeting|stand-?up", tag: meeting}
# A #hashtag typed into the Garmin name or notes refines the tag; one that starts with a
# category listed here replaces the rule's tag instead of being appended to it.
categories: [study, work, meeting, exercise, commute, chores, leisure, social, sleep]
# Note titles (the default is the tag in title case: exercise/run -> "Exercise — Run")
activity_names:
  exercise/weighttraining: Exercise — Weights
---
# Activities

The frontmatter above is the configuration; this text is yours.
