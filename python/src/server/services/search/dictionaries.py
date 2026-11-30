"""Consolidated keyword, stop-word, framework, and language dictionaries for search operations."""

STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "by", "for", "from",
    "has", "have", "he", "in", "is", "it", "its", "of", "on", "that", "the",
    "to", "was", "will", "with", "what", "when", "where", "which", "who",
    "why", "how", "can", "could", "should", "would", "may", "might", "must",
    "shall", "do", "does", "did", "done", "this", "these", "those", "there",
    "their", "them", "they", "we", "you", "your", "our", "us", "am", "im",
    "me", "my", "i", "if", "so", "or", "but", "not", "no", "yes",
}

TECHNICAL_STOP_WORDS = {
    "get", "set", "use", "using", "used", "make", "made", "create", "created",
    "add", "added", "remove", "removed", "update", "updated", "delete", "deleted",
    "need", "needs", "want", "wants", "like", "example", "examples", "please",
    "help", "show", "find", "search", "look", "looking", "implement",
    "implementing", "implemented", "implementation",
}

PRESERVE_KEYWORDS = {
    "api", "auth", "authentication", "authorization", "database", "db", "sql",
    "query", "queries", "function", "functions", "class", "classes", "method",
    "methods", "variable", "variables", "array", "arrays", "object", "objects",
    "type", "types", "interface", "interfaces", "component", "components",
    "module", "modules", "package", "packages", "library", "libraries",
    "framework", "frameworks", "server", "client", "request", "response",
    "http", "https", "rest", "graphql", "websocket", "async", "await",
    "promise", "callback", "event", "events", "error", "errors", "exception",
    "exceptions", "debug", "debugging", "test", "tests", "testing", "unit",
    "integration", "e2e", "docker", "kubernetes", "container", "containers",
    "deployment", "deploy", "git", "github", "gitlab", "version", "versions",
    "branch", "branches", "commit", "commits", "pull", "push", "merge",
    "rebase", "python", "javascript", "typescript", "java", "golang", "rust",
    "react", "vue", "angular", "next", "nuxt", "express", "django", "flask",
    "postgresql", "postgres", "mysql", "mongodb", "redis", "supabase", "aws",
    "azure", "gcp", "cloud", "serverless", "lambda", "jwt", "oauth", "token",
    "tokens", "session", "sessions", "cookie", "cookies",
}

FRAMEWORKS = [
    "react", "angular", "vue", "django", "flask", "fastapi", "express",
    "spring", "rails", "laravel", "tensorflow", "pytorch", "pandas", "numpy",
    "matplotlib", "opencv",
]

PROGRAMMING_LANGUAGES = [
    "python", "javascript", "java", "c++", "cpp", "c#", "csharp", "ruby",
    "go", "golang", "rust", "swift", "kotlin", "scala", "php", "typescript",
    "html", "css", "sql", "bash", "shell", "r", "matlab", "julia", "perl",
    "lua", "dart", "elixir",
]

__all__ = [
    "FRAMEWORKS",
    "PRESERVE_KEYWORDS",
    "PROGRAMMING_LANGUAGES",
    "STOP_WORDS",
    "TECHNICAL_STOP_WORDS",
]
