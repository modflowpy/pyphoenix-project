window.BENCHMARK_DATA = {
  "lastUpdate": 1798471389345,
  "repoUrl": "https://github.com/modflowpy/pyphoenix-project",
  "entries": {
    "flopy4 benchmarks": [
      {
        "commit": {
          "author": {
            "name": "wpbonelli",
            "username": "wpbonelli",
            "email": "wbonelli@ucar.edu"
          },
          "committer": {
            "name": "GitHub",
            "username": "web-flow",
            "email": "noreply@github.com"
          },
          "id": "c045de0424241604c0d2cc3a67eee76bd7d621cb",
          "message": "refactoring binary file loader, follow MF6 IDM (#514)\n\nSome refactoring\n\n* build the external binary file list row spec from the same column classification the text reader uses, instead of a separate field walk, so the two paths can't disagree on field order or kind\n* read the file with one np.frombuffer call instead of a loop\n\nAnd follow MF6, specifically IDM's StructArray%read_from_binary, on some things:\n\n* reject binary input when BOUNDNAMES puts a text column in the row\n* drop a partial trailing row rather than raising\n* don't require a cellid column\n\nFollowup to #511 and #512",
          "timestamp": "2026-10-27T21:34:03Z",
          "url": "https://github.com/modflowpy/pyphoenix-project/commit/c045de0424241604c0d2cc3a67eee76bd7d621cb"
        },
        "date": 1793136985278,
        "tool": "customSmallerIsBetter",
        "benches": [
          {
            "name": "load (smoke): flopy4",
            "value": 0.06331237499999531,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (smoke): flopy4 / flopy3",
            "value": 0.2874419867716803,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (standard): flopy4",
            "value": 0.2957782649999956,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (standard): flopy4 / flopy3",
            "value": 0.2847417101970213,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4",
            "value": 6.4553199179999865,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4 / flopy3",
            "value": 0.2739360585245829,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (smoke): flopy4",
            "value": 0.06957334000000515,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (smoke): flopy4 / flopy3",
            "value": 0.2945820830356303,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4",
            "value": 0.36265457300000037,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4 / flopy3",
            "value": 0.23985015409538235,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4",
            "value": 8.480395589000011,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4 / flopy3",
            "value": 0.32738824406952866,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (smoke): flopy4",
            "value": 0.09616814799998963,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (smoke): flopy4 / flopy3",
            "value": 0.47410534347366734,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4",
            "value": 0.7625356850000173,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4 / flopy3",
            "value": 0.2899661302326354,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4",
            "value": 10.713131043999965,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4 / flopy3",
            "value": 0.37727099146418286,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "cold start: flopy4",
            "value": 1.0416458579999954,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          }
        ]
      },
      {
        "commit": {
          "author": {
            "name": "wpbonelli",
            "username": "wpbonelli",
            "email": "wbonelli@ucar.edu"
          },
          "committer": {
            "name": "GitHub",
            "username": "web-flow",
            "email": "noreply@github.com"
          },
          "id": "40bbbca04cc22c96f54cd37db68dbf44b11d92d8",
          "message": "tweak benchmark reporting (#517)\n\n* separate load, load + materialize, write and peak memory sections\n* separate whole-tier and single-model tables\n* make it obvious which tier each table is for\n* explain some stuff better\n* clean up robot-speak",
          "timestamp": "2026-10-27T22:18:31Z",
          "url": "https://github.com/modflowpy/pyphoenix-project/commit/40bbbca04cc22c96f54cd37db68dbf44b11d92d8"
        },
        "date": 1793141215355,
        "tool": "customSmallerIsBetter",
        "benches": [
          {
            "name": "load (smoke): flopy4",
            "value": 0.0871356880000036,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (smoke): flopy4 / flopy3",
            "value": 0.2767427525636134,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (standard): flopy4",
            "value": 0.4051417550000025,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (standard): flopy4 / flopy3",
            "value": 0.2780990221101504,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4",
            "value": 8.103261509999982,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4 / flopy3",
            "value": 0.2502170805133106,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (smoke): flopy4",
            "value": 0.09762243199999432,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (smoke): flopy4 / flopy3",
            "value": 0.2837956343138033,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4",
            "value": 0.508111318999994,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4 / flopy3",
            "value": 0.23705280834623815,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4",
            "value": 10.857328731999928,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4 / flopy3",
            "value": 0.3059882857333802,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (smoke): flopy4",
            "value": 0.1337511950000021,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (smoke): flopy4 / flopy3",
            "value": 0.46357050639745123,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4",
            "value": 1.0192416189999847,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4 / flopy3",
            "value": 0.2913635875968151,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4",
            "value": 13.571617392999997,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4 / flopy3",
            "value": 0.3632498939282548,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "cold start: flopy4",
            "value": 1.261884479999992,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          }
        ]
      },
      {
        "commit": {
          "author": {
            "name": "wpbonelli",
            "username": "wpbonelli",
            "email": "wbonelli@ucar.edu"
          },
          "committer": {
            "name": "GitHub",
            "username": "web-flow",
            "email": "noreply@github.com"
          },
          "id": "752028f552662a67aab89940f0637852b736a0d7",
          "message": "misc (#532)\n\n* revise simplify default package name/path rules #495 to follow MF6's default naming rules\n* check string keys from the DFN pk/fk metadata",
          "timestamp": "2026-11-02T12:36:28Z",
          "url": "https://github.com/modflowpy/pyphoenix-project/commit/752028f552662a67aab89940f0637852b736a0d7"
        },
        "date": 1793629169095,
        "tool": "customSmallerIsBetter",
        "benches": [
          {
            "name": "load (standard): flopy4",
            "value": 0.22316711199999872,
            "unit": "s",
            "extra": "AMD EPYC 9V45 96-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (standard): flopy4 / flopy3",
            "value": 0.27065521211302074,
            "unit": "ratio",
            "extra": "AMD EPYC 9V45 96-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4",
            "value": 4.6846002290000115,
            "unit": "s",
            "extra": "AMD EPYC 9V45 96-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4 / flopy3",
            "value": 0.2496648406498084,
            "unit": "ratio",
            "extra": "AMD EPYC 9V45 96-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4",
            "value": 0.2678767310000012,
            "unit": "s",
            "extra": "AMD EPYC 9V45 96-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4 / flopy3",
            "value": 0.21180678129413685,
            "unit": "ratio",
            "extra": "AMD EPYC 9V45 96-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4",
            "value": 6.107205644999965,
            "unit": "s",
            "extra": "AMD EPYC 9V45 96-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4 / flopy3",
            "value": 0.312430109545782,
            "unit": "ratio",
            "extra": "AMD EPYC 9V45 96-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4",
            "value": 0.6960549450000002,
            "unit": "s",
            "extra": "AMD EPYC 9V45 96-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4 / flopy3",
            "value": 0.360786710948489,
            "unit": "ratio",
            "extra": "AMD EPYC 9V45 96-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4",
            "value": 10.825767976999941,
            "unit": "s",
            "extra": "AMD EPYC 9V45 96-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4 / flopy3",
            "value": 0.5187781001729915,
            "unit": "ratio",
            "extra": "AMD EPYC 9V45 96-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "cold start: flopy4",
            "value": 0.9394271170000081,
            "unit": "s",
            "extra": "AMD EPYC 9V45 96-Core Processor, Linux, Python 3.11.16"
          }
        ]
      },
      {
        "commit": {
          "author": {
            "name": "wpbonelli",
            "username": "wpbonelli",
            "email": "wbonelli@ucar.edu"
          },
          "committer": {
            "name": "GitHub",
            "username": "web-flow",
            "email": "noreply@github.com"
          },
          "id": "83728fdcbcc6ceed33c60050142dce6b79fbf52a",
          "message": "dune it (#547)\n\nepigraph",
          "timestamp": "2026-11-06T01:45:01Z",
          "url": "https://github.com/modflowpy/pyphoenix-project/commit/83728fdcbcc6ceed33c60050142dce6b79fbf52a"
        },
        "date": 1794236560103,
        "tool": "customSmallerIsBetter",
        "benches": [
          {
            "name": "load (standard): flopy4",
            "value": 0.40752574299999367,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (standard): flopy4 / flopy3",
            "value": 0.26110791573653136,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4",
            "value": 8.132867771999997,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4 / flopy3",
            "value": 0.24634513198726982,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4",
            "value": 0.5078861470000078,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4 / flopy3",
            "value": 0.21656958478001573,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4",
            "value": 10.866563444999997,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4 / flopy3",
            "value": 0.30124184809801147,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4",
            "value": 1.273596973999986,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4 / flopy3",
            "value": 0.3671015335843344,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4",
            "value": 19.578283177000003,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4 / flopy3",
            "value": 0.5119584039335262,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "cold start: flopy4",
            "value": 1.4637448080000013,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          }
        ]
      },
      {
        "commit": {
          "author": {
            "name": "wpbonelli",
            "username": "wpbonelli",
            "email": "wbonelli@ucar.edu"
          },
          "committer": {
            "name": "GitHub",
            "username": "web-flow",
            "email": "noreply@github.com"
          },
          "id": "33b0f67007ff864103837f21a37478fadaa88109",
          "message": "regenerate mf6 module with boundname fix (#550)\n\nAccommodate MODFLOW-ORG/modflow-devtools#410. CHDG, DRNG, EVTA, GHBG, RCHA, RIVG and WELG have no BOUNDNAMES option, so an observation on them can't name a boundary. MF6 now rejects that too (MODFLOW-ORG/modflow6#3127)",
          "timestamp": "2026-11-11T16:44:04Z",
          "url": "https://github.com/modflowpy/pyphoenix-project/commit/33b0f67007ff864103837f21a37478fadaa88109"
        },
        "date": 1794839505882,
        "tool": "customSmallerIsBetter",
        "benches": [
          {
            "name": "load (standard): flopy4",
            "value": 0.293002357000006,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (standard): flopy4 / flopy3",
            "value": 0.2786897125631448,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4",
            "value": 6.303940851999982,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4 / flopy3",
            "value": 0.2665756518220436,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4",
            "value": 0.3652806879999986,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4 / flopy3",
            "value": 0.22285881255193768,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4",
            "value": 8.415567640000006,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4 / flopy3",
            "value": 0.32899995330232046,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4",
            "value": 0.9523542249999934,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4 / flopy3",
            "value": 0.3713116658050174,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4",
            "value": 15.475792393999996,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4 / flopy3",
            "value": 0.5549508569029624,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "cold start: flopy4",
            "value": 1.0286097739999889,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          }
        ]
      },
      {
        "commit": {
          "author": {
            "name": "wpbonelli",
            "username": "wpbonelli",
            "email": "wbonelli@ucar.edu"
          },
          "committer": {
            "name": "GitHub",
            "username": "web-flow",
            "email": "noreply@github.com"
          },
          "id": "5bdb5bbf0d3b498e5fa89c7d6ab009259837025b",
          "message": "make period_states independent of object model (#554)\n\ntweak the signature/logic so it doesn't depend on the object model",
          "timestamp": "2026-11-20T15:01:33Z",
          "url": "https://github.com/modflowpy/pyphoenix-project/commit/5bdb5bbf0d3b498e5fa89c7d6ab009259837025b"
        },
        "date": 1795453692193,
        "tool": "customSmallerIsBetter",
        "benches": [
          {
            "name": "load (standard): flopy4",
            "value": 0.3716621819999659,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (standard): flopy4 / flopy3",
            "value": 0.26600884866802516,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4",
            "value": 7.839565265999909,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4 / flopy3",
            "value": 0.26653210605138355,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4",
            "value": 0.4670797829999742,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4 / flopy3",
            "value": 0.21758908344643435,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4",
            "value": 10.74408477899999,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4 / flopy3",
            "value": 0.3278560500335102,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4",
            "value": 1.2144638380000288,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4 / flopy3",
            "value": 0.3579751606358633,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4",
            "value": 19.762006272999997,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4 / flopy3",
            "value": 0.5461655018561187,
            "unit": "ratio",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "cold start: flopy4",
            "value": 1.3026333750000276,
            "unit": "s",
            "extra": "AMD EPYC 9V74 80-Core Processor, Linux, Python 3.11.16"
          }
        ]
      },
      {
        "commit": {
          "author": {
            "name": "wpbonelli",
            "username": "wpbonelli",
            "email": "wbonelli@ucar.edu"
          },
          "committer": {
            "name": "GitHub",
            "username": "web-flow",
            "email": "noreply@github.com"
          },
          "id": "a3c4ca9292d97224e70b5e8c559abd0dd7ea7510",
          "message": "fix: hide legacy keyword translation from type checkers (#556)\n\nPyright uses a metaclass __call__ in place of __init__. We have a metaclass for supporting flopy3 keywords (#503) whose type hints are getting picked up, e.g. Npf() is getting typed Any. The vertex discretizations' metaclass has the same problem.\n\nDefine both __call__ methods only at runtime, so type checkers see the attrs __init__. Runtime behavior is unchanged. This will make Pyright flag raw values given for record fields, like Npf(rewet=(1.0, 1, 0)), which the converter accepts at runtime. Generated constructor stubs should eventually fix this.",
          "timestamp": "2026-11-29T12:26:03Z",
          "url": "https://github.com/modflowpy/pyphoenix-project/commit/a3c4ca9292d97224e70b5e8c559abd0dd7ea7510"
        },
        "date": 1796061946182,
        "tool": "customSmallerIsBetter",
        "benches": [
          {
            "name": "load (standard): flopy4",
            "value": 0.3978686539999927,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (standard): flopy4 / flopy3",
            "value": 0.2747009149407912,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4",
            "value": 8.104176623,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4 / flopy3",
            "value": 0.25128379238057846,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4",
            "value": 0.49180292100000145,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4 / flopy3",
            "value": 0.21981569363616846,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4",
            "value": 10.641970656000012,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4 / flopy3",
            "value": 0.3093661798111164,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4",
            "value": 1.2859145780000176,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4 / flopy3",
            "value": 0.3700777779869714,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4",
            "value": 19.48235533000002,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4 / flopy3",
            "value": 0.5156561765558877,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "cold start: flopy4",
            "value": 1.3087935020000003,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          }
        ]
      },
      {
        "commit": {
          "author": {
            "name": "mjreno",
            "username": "mjreno",
            "email": "renomik@gmail.com"
          },
          "committer": {
            "name": "GitHub",
            "username": "web-flow",
            "email": "noreply@github.com"
          },
          "id": "7321b761963f0677eb51aec11079c0e189344b86",
          "message": "ci: add MODFLOW 6 round-trip test and workflow (#560)",
          "timestamp": "2026-12-07T13:33:53Z",
          "url": "https://github.com/modflowpy/pyphoenix-project/commit/7321b761963f0677eb51aec11079c0e189344b86"
        },
        "date": 1796667114291,
        "tool": "customSmallerIsBetter",
        "benches": [
          {
            "name": "load (standard): flopy4",
            "value": 0.40018276300000366,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (standard): flopy4 / flopy3",
            "value": 0.2817242122506566,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4",
            "value": 7.790339394,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4 / flopy3",
            "value": 0.24772313034230647,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4",
            "value": 0.48942477499999626,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4 / flopy3",
            "value": 0.2252189015066875,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4",
            "value": 10.400301154999966,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4 / flopy3",
            "value": 0.3044609145299996,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4",
            "value": 1.2516877210000104,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4 / flopy3",
            "value": 0.36629403855602577,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4",
            "value": 19.58477267000012,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4 / flopy3",
            "value": 0.508831859215055,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "cold start: flopy4",
            "value": 1.2643388770000001,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          }
        ]
      },
      {
        "commit": {
          "author": {
            "name": "mjreno",
            "username": "mjreno",
            "email": "renomik@gmail.com"
          },
          "committer": {
            "name": "GitHub",
            "username": "web-flow",
            "email": "noreply@github.com"
          },
          "id": "355a6984f1527cb1020e45e6cab327f44d4bdf40",
          "message": "docs(readme): add workflow status badges (#563)",
          "timestamp": "2026-12-08T11:00:14Z",
          "url": "https://github.com/modflowpy/pyphoenix-project/commit/355a6984f1527cb1020e45e6cab327f44d4bdf40"
        },
        "date": 1797293591434,
        "tool": "customSmallerIsBetter",
        "benches": [
          {
            "name": "load (standard): flopy4",
            "value": 0.6208808909999846,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (standard): flopy4 / flopy3",
            "value": 0.4171047143852966,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4",
            "value": 10.363695584000027,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4 / flopy3",
            "value": 0.3135618841233673,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4",
            "value": 0.7162171260000036,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4 / flopy3",
            "value": 0.2918192068542904,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4",
            "value": 12.883804286999975,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4 / flopy3",
            "value": 0.3532983189812441,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4",
            "value": 1.2531627479999656,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4 / flopy3",
            "value": 0.34886555910682554,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4",
            "value": 19.568682468999896,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4 / flopy3",
            "value": 0.5242204928443689,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "cold start: flopy4",
            "value": 1.268723983000001,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          }
        ]
      },
      {
        "commit": {
          "author": {
            "name": "wpbonelli",
            "username": "wpbonelli",
            "email": "wbonelli@ucar.edu"
          },
          "committer": {
            "name": "GitHub",
            "username": "web-flow",
            "email": "noreply@github.com"
          },
          "id": "b4a4f0fe2646d73b999d12f50b02599575c88f7f",
          "message": "relax memory checking (#585)\n\nI think this should close #584",
          "timestamp": "2026-12-19T21:25:23Z",
          "url": "https://github.com/modflowpy/pyphoenix-project/commit/b4a4f0fe2646d73b999d12f50b02599575c88f7f"
        },
        "date": 1797861851639,
        "tool": "customSmallerIsBetter",
        "benches": [
          {
            "name": "load (standard): flopy4",
            "value": 0.37519564300000496,
            "unit": "s",
            "extra": "INTEL(R) XEON(R) PLATINUM 8573C, Linux, Python 3.11.16"
          },
          {
            "name": "load (standard): flopy4 / flopy3",
            "value": 0.2967989799754977,
            "unit": "ratio",
            "extra": "INTEL(R) XEON(R) PLATINUM 8573C, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4",
            "value": 7.285275981999973,
            "unit": "s",
            "extra": "INTEL(R) XEON(R) PLATINUM 8573C, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4 / flopy3",
            "value": 0.2569562638094387,
            "unit": "ratio",
            "extra": "INTEL(R) XEON(R) PLATINUM 8573C, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4",
            "value": 0.4682166360000082,
            "unit": "s",
            "extra": "INTEL(R) XEON(R) PLATINUM 8573C, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4 / flopy3",
            "value": 0.2528152685096106,
            "unit": "ratio",
            "extra": "INTEL(R) XEON(R) PLATINUM 8573C, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4",
            "value": 9.563637703999973,
            "unit": "s",
            "extra": "INTEL(R) XEON(R) PLATINUM 8573C, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4 / flopy3",
            "value": 0.31069735518249825,
            "unit": "ratio",
            "extra": "INTEL(R) XEON(R) PLATINUM 8573C, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4",
            "value": 0.73108131299999,
            "unit": "s",
            "extra": "INTEL(R) XEON(R) PLATINUM 8573C, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4 / flopy3",
            "value": 0.26087836519430424,
            "unit": "ratio",
            "extra": "INTEL(R) XEON(R) PLATINUM 8573C, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4",
            "value": 6.247858052999959,
            "unit": "s",
            "extra": "INTEL(R) XEON(R) PLATINUM 8573C, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4 / flopy3",
            "value": 0.19442119936348567,
            "unit": "ratio",
            "extra": "INTEL(R) XEON(R) PLATINUM 8573C, Linux, Python 3.11.16"
          },
          {
            "name": "cold start: flopy4",
            "value": 1.2689173950000026,
            "unit": "s",
            "extra": "INTEL(R) XEON(R) PLATINUM 8573C, Linux, Python 3.11.16"
          }
        ]
      },
      {
        "commit": {
          "author": {
            "name": "mjreno",
            "username": "mjreno",
            "email": "renomik@gmail.com"
          },
          "committer": {
            "name": "GitHub",
            "username": "web-flow",
            "email": "noreply@github.com"
          },
          "id": "064218bc0f953ee14c0bb0072bc4e4ff9bf4ebff",
          "message": "fix(load): ignore single-instance package pnames on load (#586)",
          "timestamp": "2026-12-23T12:54:59Z",
          "url": "https://github.com/modflowpy/pyphoenix-project/commit/064218bc0f953ee14c0bb0072bc4e4ff9bf4ebff"
        },
        "date": 1798471386226,
        "tool": "customSmallerIsBetter",
        "benches": [
          {
            "name": "load (standard): flopy4",
            "value": 0.39917343999999844,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (standard): flopy4 / flopy3",
            "value": 0.27632420808022856,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4",
            "value": 7.878984078999963,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load (large): flopy4 / flopy3",
            "value": 0.25148629472145084,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4",
            "value": 0.4952766440000005,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (standard): flopy4 / flopy3",
            "value": 0.22278612084971677,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4",
            "value": 10.557434602000058,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "load-materialize (large): flopy4 / flopy3",
            "value": 0.30777306715919805,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4",
            "value": 0.8475843840000152,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (standard): flopy4 / flopy3",
            "value": 0.22977813720507584,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4",
            "value": 7.050578327000039,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "write (large): flopy4 / flopy3",
            "value": 0.18586171841915544,
            "unit": "ratio",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          },
          {
            "name": "cold start: flopy4",
            "value": 1.3014643070000034,
            "unit": "s",
            "extra": "AMD EPYC 7763 64-Core Processor, Linux, Python 3.11.16"
          }
        ]
      }
    ]
  }
}