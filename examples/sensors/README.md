# Multi-file sensor readings

The [three C files and shared header](input) implement a four-reading circular window. Readings outside the configured range are rejected. The minimum and maximum cover the full accepted history, while the average uses the current window.

```sh
rattle-migrate examples/sensors/input build/sensors --project --mode error --bazel --json
scripts/compare-sensors
```

The CLI preprocesses each C file separately, preserves file-local function names and links the definitions into one Rattle program. It checks that `sensor_init` writes zero to every field and array element before first use, then folds the call into a complete initializer. The report lists this under `warnings`, and the project passes strict mode without repairs. The driver runs an empty batch, a partial window and an overflowing batch. The expected last line is

```text
batch2: added=4 acc=7 rej=2 fill=4 head=3 avg=25 min=-8 max=40
```

Run `scripts/compare-sensors native` for the proof build. The [performance workload](../../benchmarks/drivers/sensors.c) uses a separate seeded stream of 20 million readings.

## Use a compilation database

CMake can generate a [compilation database](https://clang.llvm.org/docs/JSONCompilationDatabase.html) for this example. Run these commands from the repository root with a Makefiles or Ninja generator.

```sh
cmake -S examples/sensors -B build/sensors-cmake -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DCMAKE_BUILD_TYPE=Release
rattle-migrate examples/sensors/input build/from-db --project --compile-commands build/sensors-cmake/compile_commands.json --bazel --json
```

Open `build/from-db/report.json`. The `compilation` field lists the C standard and selected flags for each file. In this example the release configuration defines `NDEBUG` and the project includes the input directory. When the database covers several applications, select the relevant files with repeated `--unit` arguments. Use a database generated for a single configuration.
