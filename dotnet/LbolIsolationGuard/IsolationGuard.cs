using System;
using System.IO;

namespace LbolIsolationGuard
{
    public static class IsolationGuard
    {
        private static string GetEnv(string primary, string legacy)
        {
            string val = Environment.GetEnvironmentVariable(primary);
            return string.IsNullOrWhiteSpace(val) ? Environment.GetEnvironmentVariable(legacy) : val;
        }

        public static string GetApprovedRoot()
        {
            string approved = GetEnv("LBOL_BENCH_APPROVED_ROOT", "KG_SWARM_APPROVED_ROOT");
            if (!string.IsNullOrWhiteSpace(approved))
            {
                return approved;
            }
            string output = GetEnv("LBOL_BENCH_OUTPUT", "KG_SWARM_OUTPUT");
            if (!string.IsNullOrWhiteSpace(output) && Path.IsPathRooted(output))
            {
                string parent = Path.GetDirectoryName(Path.GetFullPath(output).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
                if (!string.IsNullOrWhiteSpace(parent))
                {
                    return parent;
                }
            }
            throw new InvalidOperationException("isolation_failed: set LBOL_BENCH_APPROVED_ROOT or absolute LBOL_BENCH_OUTPUT");
        }

        public static string ValidateUnder(string path, string approved)
        {
            if (string.IsNullOrWhiteSpace(path) || !Path.IsPathRooted(path))
                throw new InvalidOperationException("isolation_failed: absolute path required: " + path);

            string full = Path.GetFullPath(path);
            string root = Path.GetFullPath(approved)
                .TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar)
                + Path.DirectorySeparatorChar;

            if (!full.StartsWith(root, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("isolation_failed: path outside approved root: " + full);

            for (string p = full; !string.IsNullOrEmpty(p); p = Path.GetDirectoryName(p))
            {
                if ((Directory.Exists(p) || File.Exists(p))
                    && (File.GetAttributes(p) & FileAttributes.ReparsePoint) != 0)
                    throw new InvalidOperationException("isolation_failed: reparse path denied: " + p);
            }
            return full;
        }

        public static string RequiredEnv(string primary, string legacy, string approvedRoot)
        {
            return ValidateUnder(GetEnv(primary, legacy), approvedRoot);
        }

        public static string ResolveSaveRoot()
        {
            string iso = GetEnv("LBOL_BENCH_ISOLATED", "KG_SWARM_ISOLATED");
            if (!string.Equals(iso, "1", StringComparison.Ordinal))
                throw new InvalidOperationException("isolation_failed: LBOL_BENCH_ISOLATED!=1");

            string approved = GetApprovedRoot();
            string output = RequiredEnv("LBOL_BENCH_OUTPUT", "KG_SWARM_OUTPUT", approved);
            string save = RequiredEnv("LBOL_BENCH_SAVE_ROOT", "KG_SWARM_SAVE_ROOT", approved);
            string prefix = output.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar)
                + Path.DirectorySeparatorChar;

            if (!save.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("isolation_failed: save root must be a strict child of output directory");
            return save;
        }

        public static void CheckSaveFileName(string filename)
        {
            if (string.IsNullOrWhiteSpace(filename)
                || Path.IsPathRooted(filename)
                || filename.IndexOfAny(new[] { '/', '\\', ':' }) >= 0
                || filename == "."
                || filename == "..")
                throw new InvalidOperationException("isolation_failed: unsafe save filename: " + filename);

            ValidateUnder(Path.Combine(ResolveSaveRoot(), filename), GetApprovedRoot());
        }
    }
}
