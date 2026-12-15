# Narration and shot list for the walkthrough video. Every figure quoted here was read from the
# running application (validation run #2 and optimization run #2 of the FIR example) or from
# docs/examples/RESULTS.md; render.py does not invent any numbers.
#
# A scene has a title, the app route shown under it, and beats. A beat shows one screenshot from
# build/shots and speaks its lines; each line is one caption. The view inside the screenshot is
#   scroll: (start, end) as fractions of the scrollable height, or
#   box / box2: (x, y, width) in screenshot pixels, panned from box to box2.

SCENES = [
    {
        "card": "intro",
        "lines": [
            "This is m2c. It converts a fixed-size subset of MATLAB into portable embedded C.",
            "It then compiles that C, runs it, and checks every output against MATLAB itself.",
            "This tour covers each page, using the fifteen-tap FIR filter that ships as an example.",
        ],
    },
    {
        "title": "Landing page", "route": "/",
        "beats": [
            {"shot": "01_landing", "scroll": (0, 0), "lines": [
                "The landing page says what the tool accepts, and how each conversion is checked.",
                "AI assistance is optional. It explains and suggests, but never edits the generated code.",
            ]},
            {"shot": "01_landing", "scroll": (0.25, 1), "lines": [
                "Below, a MATLAB excerpt sits next to the C the generator produced for it, each statement tagged with its MATLAB line.",
                "Anything that executes code runs in a separate worker process, never inside the web server.",
            ]},
        ],
    },
    {
        "title": "Dashboard", "route": "/app",
        "beats": [
            {"shot": "02_dashboard", "scroll": (0, 0.15), "lines": [
                "The dashboard is the home of the workspace. It lists every project, with the state of analysis, conversion, validation and optimization.",
                "Projects can be filtered, opened or deleted from this table.",
            ]},
            {"shot": "02_dashboard", "scroll": (0.15, 1), "lines": [
                "Below it is a log of recent activity. The tools found on the worker are shown at the foot of the sidebar.",
            ]},
        ],
    },
    {
        "title": "New conversion", "route": "/app/new",
        "beats": [
            {"shot": "03_new", "scroll": (0, 0), "lines": [
                "New conversion creates a project from uploaded M-files or pasted code.",
                "Uploads are checked: MATLAB identifier names, 256 kilobytes per file, and 32 files per project.",
                "Creating the project runs the analysis straight away.",
            ]},
        ],
    },
    {
        "title": "Project overview", "route": "/app/p/4",
        "beats": [
            {"shot": "04_overview", "scroll": (0, 0.6), "lines": [
                "Each project opens on its overview. The pipeline table shows the latest result of every stage.",
                "This FIR filter is analysed, generated and compiled, and numerically validated: twenty of twenty cases.",
                "The MATLAB sources can be read and edited here.",
            ]},
        ],
    },
    {
        "title": "MATLAB analysis", "route": "/app/p/4/analysis",
        "beats": [
            {"shot": "05_analysis_summary", "scroll": (0, 1), "lines": [
                "MATLAB analysis parses the code without running it.",
                "It takes classes and fixed sizes from the arguments block, builds the call graph and gives a feasibility verdict.",
            ]},
            {"shot": "05_analysis_diagnostics", "scroll": (0, 0), "lines": [
                "Diagnostics list each warning and error with its file, its line, and a suggested change.",
            ]},
            {"shot": "05_analysis_variables", "scroll": (0, 0), "lines": [
                "Variables and types shows the class and size inferred for every variable.",
            ]},
            {"shot": "05_analysis_builtins", "scroll": (0, 0), "lines": [
                "And MATLAB functions lists each built-in the code calls, and how it is handled in C.",
            ]},
        ],
    },
    {
        "title": "Code generation", "route": "/app/p/4/code",
        "beats": [
            {"shot": "06_codegen", "scroll": (0, 0), "lines": [
                "Code generation runs on the worker. Settings choose the C standard, double or float, the loop counter type, and where local arrays live.",
            ]},
            {"shot": "06_codegen", "scroll": (0.2, 1), "lines": [
                "The output is plain C with fixed-size arrays and no heap allocation.",
                "The host build reported zero warnings. Builds for Cortex-M4, Cortex-M0 and RISC-V can be added here, and the optimization page measures them.",
                "Other tabs show compiler output, the function mapping, memory use, and the decisions the converter made.",
            ]},
        ],
    },
    {
        "title": "Code comparison", "route": "/app/p/4/compare",
        "beats": [
            {"shot": "07_compare", "scroll": (0, 0), "lines": [
                "Code comparison puts the MATLAB and the generated C side by side.",
            ]},
            {"shot": "07_compare_trace", "box": (300, 170, 1500), "box2": (300, 330, 1500), "lines": [
                "Clicking MATLAB line seventeen highlights the two C lines generated from it.",
                "Every C statement can be traced back to the MATLAB line it came from.",
            ]},
        ],
    },
    {
        "title": "Test cases", "route": "/app/p/4/tests",
        "beats": [
            {"shot": "08_tests", "scroll": (0, 0.2), "lines": [
                "Test cases are generated from the input types, the validators, and the hazards found by analysis.",
            ]},
            {"shot": "08_tests", "scroll": (0.2, 1), "lines": [
                "This suite has twenty cases: random inputs, boundaries, zeros, very large and very small values, and impulse, step and ramp patterns.",
                "The same seed always gives the same cases, and cases can also be added by hand.",
            ]},
        ],
    },
    {
        "title": "Validation", "route": "/app/p/4/validation",
        "beats": [
            {"shot": "09_validation", "scroll": (0, 0.25), "lines": [
                "Validation runs the original MATLAB, here R2023a, and the generated C on the same inputs, and compares them case by case.",
            ]},
            {"shot": "09_validation", "box": (300, 465, 1500), "box2": (300, 465, 1500), "lines": [
                "All twenty cases passed. The largest relative error was about five times ten to the minus fourteen.",
                "The largest absolute error comes from case thirteen, whose inputs are ten to the power one hundred and fifty.",
            ]},
            {"shot": "09_validation_case", "scroll": (0.45, 1), "lines": [
                "Opening a case shows its inputs, both outputs, and the element with the largest error.",
            ]},
        ],
    },
    {
        "title": "Optimization", "route": "/app/p/4/optimization",
        "beats": [
            {"shot": "10_opt_findings", "scroll": (0, 1), "lines": [
                "Optimization starts with findings from a static look at the generated program, such as stack use and double-precision arithmetic.",
            ]},
            {"shot": "10_opt_regression", "scroll": (0.3, 1), "lines": [
                "Selected rewrites are applied to a copy, and both versions are regression-tested against MATLAB.",
                "This run switched the code to single precision. It passed nineteen of twenty cases; case thirteen now fails, so the run is marked as new failures.",
            ]},
            {"shot": "10_opt_measure", "scroll": (0.45, 0.62), "lines": [
                "Timing uses five interleaved rounds. The change stayed inside the noise, so the verdict is no measurable difference.",
                "Code size did shrink. On Cortex-M4 the text section went from 168 to 146 bytes.",
            ]},
            {"shot": "10_opt_diff", "scroll": (0.3, 1), "lines": [
                "Code changes shows the exact difference between the two versions.",
            ]},
        ],
    },
    {
        "title": "Reports", "route": "/app/p/4/reports",
        "beats": [
            {"shot": "11_reports", "scroll": (0, 0), "lines": [
                "Reports are built on request from the stored records. There are eight kinds, each as PDF, HTML or JSON.",
            ]},
            {"shot": "11_reports_validation", "scroll": (0, 0), "lines": [
                "The preview shows the report in a sandboxed frame, so nothing inside a report can run code.",
            ]},
        ],
    },
    {
        "title": "Settings", "route": "/app/settings",
        "beats": [
            {"shot": "12_settings", "scroll": (0, 0.35), "lines": [
                "Settings hold the defaults for code generation, validation tolerances and optimization targets.",
            ]},
            {"shot": "12_settings", "scroll": (0.6, 1), "lines": [
                "They also list the tools on the worker, and the execution safeguards: resource limits, an allow-list of C headers, and no execution of MATLAB that calls system, eval or file functions.",
            ]},
        ],
    },
    {
        "title": "When code cannot be converted", "route": "/app/p/8/analysis",
        "beats": [
            {"shot": "13_unsupported_summary", "scroll": (0, 0), "lines": [
                "Not everything converts. This example has no declared input types, and it calls eval.",
            ]},
            {"shot": "13_unsupported_diagnostics", "scroll": (0, 0), "lines": [
                "The analysis blocks it with three errors, each with the change that would make it convertible.",
                "Because it calls eval, MATLAB reference runs are disabled for this project as well.",
            ]},
        ],
    },
    {
        "card": "results",
        "lines": [
            "Across the eight bundled examples, seven convert and compile for every target, all with zero host warnings.",
            "Against MATLAB, five validate fully and two partially. The failing cases are reported as measured, not hidden.",
            "Not tested on this machine: GNU Octave, GCC, and the AI notes, which need a key on the server.",
        ],
    },
]

# Rows for the closing card, copied from docs/examples/RESULTS.md (MATLAB R2023a run).
RESULTS = [
    ("Basic math", "validated", "42 / 42"),
    ("Matrix operations", "validated", "44 / 44"),
    ("Signal processing", "partial", "19 / 20"),
    ("Digital filter (FIR)", "validated", "20 / 20"),
    ("Control system (PID)", "validated", "30 / 30"),
    ("Numerical solver", "partial", "24 / 34"),
    ("Fixed point (Q15)", "validated", "26 / 26"),
    ("Unsupported constructs", "not convertible", "-"),
]
