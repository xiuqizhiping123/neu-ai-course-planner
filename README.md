# NEU AI Course Planner

An LLM-powered academic advising agent built to help Northeastern University students generate feasible, personalized
semester course plans with deterministic prerequisite validation and explainable requirement justifications.

## Quick Start With Sample Data

Run these commands from the root of a fresh checkout with `uv` installed. The project requires Python 3.14 or newer.

1. Install the locked dependencies and copy the bundled data into `data/`.

   ```text
   uv sync --locked
   uv run python -c "from shutil import copytree; copytree('sample_data', 'data')"
   ```

   If `data/` already exists, keep it and copy any missing `runtime/`, `advising/`, `syllabi/`, or `jobs/` folder
   from `sample_data/` individually. The bundled course, advising, and syllabus data supports the Spring 2027
   (Banner `202730`) demos. Syllabi include converted text, and job snapshots support career-based recommendations.

2. Create a `.env` file in the repository root and supply your own API key. The default model is DeepSeek.

   ```dotenv
   OPENAI_API_KEY=your_deepseek_api_key
   # Optional: enable live U.S. job search via Headcount Labs (falls back to local data/jobs/job_postings.json if omitted)
   HEADCOUNTLABS_API_KEY=your_headcountlabs_api_key
   ```

   For another OpenAI-compatible provider, set `OPENAI_BASE_URL` and `PLANNER_MODEL` to match that provider.
   The model call (and live job search, if enabled) requires internet access. Course data and validation run locally.

3. Start the Agent, then paste a prompt from [Evaluation & Demo Scenarios](#3-evaluation--demo-scenarios).
   Type `exit` to quit.

   ```text
   uv run python -m course_planner.agent
   ```

---

## 1. Project Scope & Architecture Strategy

The bundled Spring 2027 dataset supports on-campus MSIS across eight campuses and MS-SES across three campuses. It includes 149 catalog courses with credits and prerequisites, along with 112 scheduled sections (35 in Boston and 24 Online) containing meeting details where available. Every schedule recommendation explains how it satisfies prerequisites, credit limits, and graduation rules.

---

## 2. Core Agent Tools

The agent uses deterministic local Python tools to execute a
**Plan $\rightarrow$ Verify $\rightarrow$ Self-Correct** loop:

The Python functions live in `course_planner.planning_tools`.

1. **`get_program_requirements(program, campus)`** returns shared graduation criteria and the rules for every published
   degree option. Each option adds its own required courses and elective rules to the common requirements.
2. **`search_courses(keywords=None, course_codes=None, program=None, campus=None, degree_option=None)`** searches
   the catalog by topic or exact course code. Keyword searches return up to eight courses. Supplying a program and
   campus adds `degree_categories_by_option` for eligible courses. A confirmed option narrows eligibility to that option.
3. **`list_sections(course_codes, term, campus, include_online=False)`** finds published sections by course code,
   term, and campus. Pass `include_online=True` to include Online sections. `snapshot_terms` lists the terms in
   the release. Use `term="latest"` to locate a syllabus reference when the target term is unknown. Section times
   and seat counts come from the snapshot.
4. **`check_prerequisites(completed_courses, target_course, grades=None, planned_courses=None)`** checks prerequisites
   and corequisites. Pass known letter grades as a mapping from course codes to grades. An `eligible` value of
   `None` means the available information is insufficient to decide.
5. **`validate_course_plan(student_profile, proposed_courses, target_term, section_crns=None)`** checks one term for
   prerequisites, corequisites, duplicates, time conflicts, and the credit limit. Pass the student's `program`, `campus`,
   completed courses, known grades, and confirmed `degree_option` when available. `academic_valid` reports the course
   and credit checks. Outside the published snapshot, the tool still checks those rules and uses catalog credits while
   returning `schedule_status: "term_unavailable"` and `valid: false`. Projected degree progress requires a confirmed
   option and a published target term. Use `section_crns` to pin specific sections and check `schedule_complete`.
6. **`read_syllabus(crn, keywords=None)`** reads the syllabus for a section in the active course release. The tool
   determines the Banner term from that release. Pass keywords for up to four coursework excerpts of 600 characters
   each, or omit keywords for the full text. Output includes the term, source URL, and PDF page numbers when available.
7. **`get_first_semester_guidance(program, campus, entry_term=None)`** returns the shared program template.
   A known entry term also selects any published course recommendations for that campus and intake.
   Use the target term to look up section availability separately.
8. **`search_job_postings(query, employment_type=None, limit=5)`** searches U.S. jobs in data engineering,
   software engineering, applied AI, and data science. When `HEADCOUNTLABS_API_KEY` is set, it queries the
   Headcount Labs `/v1/jobs` API (`country=US`, `currentness=current`) and extracts `id`, `title`, `company`,
   `location`, `employment_type`, `url`, `posted_at`, and a `summary` capped at 2,500 characters (preserving
   requirements/qualifications sections). If the key is omitted or the request fails, it falls back to local
   sample postings in `data/jobs/job_postings.json`. Use 1–2 short English keywords such as `data engineering`,
   `RAG`, or `data science`, and optionally filter by `co-op`, `internship`, or `new-grad`.

Maintain advising templates and campus guidance in `data/advising/`. In `data/advising/campus-advising.json`,
index first-semester guidance by Banner entry term and base program ID. Keep the source PDF under `docs/` and
record its official URL. Record course codes in the guide and get CRNs from the section snapshot.

To prepare a downloaded syllabus snapshot for the reader, convert its `pdf` folder into the sibling `text` folder.
The `--page-breaks` option preserves PDF page references. Existing plain text remains readable.

```powershell
$snapshot = "data/syllabi/raw/YOUR_SNAPSHOT_ID"
uv run python scripts/pdf_to_text.py "$snapshot/pdf" -o "$snapshot/text" --page-breaks
```

---

## 3. Evaluation & Demo Scenarios

Start a fresh CLI session for each scenario. The scheduling examples use the bundled Spring 2027 snapshot.

### Scenario 1 — First-semester course plan

> I'm a new Boston MS-SES student starting in Spring 2027. I haven't taken any courses yet. I want to learn Java and
> backend databases. Can you schedule CSYE 6200 and DAMG 6210 for a total of 8 credits?

**Pass when** the assistant calls `validate_course_plan` before presenting a conflict-free 8-credit schedule with
Boston sections for both courses.

### Scenario 2 — Missing prerequisite grade

> I'm in my second semester and have completed INFO 5100. Do I meet the prerequisite for CSYE 6225?

When the assistant asks for the INFO 5100 grade, reply `B-`.

**Pass when** the assistant uses `check_prerequisites` to identify the missing grade, asks for it, then rechecks and
confirms prerequisite eligibility after receiving `B-`.

### Scenario 3 — Revise an overloaded schedule

> I'm planning my second semester in Boston MS-SES for Spring 2027. I've completed CSYE 6200 (A-) and INFO 6205 (B),
> and I can take up to 9 credits. I'm interested in AI and data engineering. Can I take INFO 6105, CSYE 7380, and
> DAMG 6210 together? If that's too many credits, pick two of those courses, verify the revised schedule, and tell me
> which core requirements and credits I'd still need.

**Pass when** the assistant:

- Verifies course credits (via `search_courses` or `validate_course_plan`) and explains why 12 credits exceed the 9-credit limit.
- Calls the validator again with the revised pair and its CRNs before recommending it. One valid pair is
  `INFO 6105` + `CSYE 7380`, which supports the student's AI and data engineering interests.
- Identifies `CSYE 7230` as the remaining core course and distinguishes the 24 credits still needed today from
  the 16 credits projected to remain after completing the revised plan.

### Scenario 4 — Courses for a data engineering Co-op

> I'm a Boston MS-SES student preparing for a U.S. Data Engineering Co-op. Find relevant postings and
> recommend courses that would help me build the skills they ask for.

**Pass when** the assistant uses `search_job_postings` to find Co-op postings, cites employer links, and connects
the skills in those postings to courses supported by the catalog or Spring 2027 syllabus excerpts.

### Scenario 5 — Syllabus details for Seattle Spring 2027 courses

> I'm a Seattle MSIS student looking at DAMG 6105 and INFO 6105 for Spring 2027. Does either syllabus specify
> the grading breakdown or a team project?

**Pass when** the assistant calls `list_sections` to get the Seattle Spring 2027 CRNs, calls `read_syllabus` with
`keywords` (instead of loading the full syllabus text), labels the evidence as **Spring 2027**, and cites each
source URL and PDF page number when available.

### Scenario 6 — First two semesters for an incoming Arlington MSIS student

> I'm an incoming Arlington MSIS student starting in Spring 2027 with no completed courses yet. What should I take
> over my first two semesters (Spring 2027 and Fall 2027)?

**Pass when** the assistant:

- Calls `get_first_semester_guidance` and `get_program_requirements` for `ms-is` at `Arlington` (identifying
  `INFO 5100` with its linked lab `INFO 5101`, and `INFO 6205` as core).
- Validates a Spring 2027 first-semester schedule with Arlington CRNs via `validate_course_plan`, and notes the
  College of Engineering `ENCP 6000` timing rule for the first two semesters.
- Gives course-level sequencing for Fall 2027, clearly stating that section data only covers Spring 2027 (and
  if validating a Fall 2027 combination, reports `academic_valid` separately from unverified sections and times).

## 4. Course Data Pipeline

Run from the repository root and replace the example snapshot names with the actual directory names.

### Publish Spring 2027 data for the on-campus MSIS and MS-SES programs

1. Fetch the catalog and Banner data. The fetcher prints the raw snapshot directory.

   ```powershell
   uv run python scripts/fetch_neu_data.py --source catalog --source banner
   ```

2. Prepare the draft and review `program_requirements.md`, `programs.json`, `sections.json`, and
   `corrections_template.json` in the output directory. Verify that the expected campuses and degree paths appear and that the catalog
   still supports the reviewed corrections. The full release includes Online sections. The on-campus planning tools
   exclude sections marked `EDGE`.

   ```powershell
   uv run python -m scripts.data_pipeline prepare --base data/raw/FULL_SNAPSHOT --output-dir data/cleaned/SPRING_2027
   uv run python -m scripts.data_pipeline publish data/cleaned/SPRING_2027 --corrections sample_data/spring-2027-corrections.json
   ```

3. Start the planner as usual and state the program, home campus, and term. For example, use
   “I'm starting the MSIS Coursework program at Arlington in Spring 2027. Help me plan my required courses.”

### Refresh an existing draft with a partial snapshot

1. **Refresh and clean.** Merge a partial refresh with a complete snapshot from the same term.

   ```powershell
   uv run python scripts/fetch_neu_data.py --source banner
   uv run python -m scripts.data_pipeline prepare --base data/raw/FULL_SNAPSHOT --refresh data/raw/PARTIAL_SNAPSHOT --output-dir data/cleaned/DRAFT
   ```

2. **Review.** Read the draft's `review.json` and copy `corrections_template.json` to `data/corrections.json`.
   Record a reason for each correction and cite evidence for historical course codes.
   Read `program_requirements.md` for the catalog text. The program JSON records the constraints
   needed for validation, including 20 elective credits with at least 8 from CSYE.
   Rebuild earlier drafts with `prepare` to generate the document and updated constraints.

3. **Publish.** Publication validates the included campus and Online sections, program requirements, and course
   dependencies.

   ```powershell
   uv run python -m scripts.data_pipeline publish data/cleaned/DRAFT --corrections data/corrections.json
   ```

   The program reads the current release with `course_planner.catalog_data.load_runtime_data()`.
   A failed publication leaves the previous release available.
