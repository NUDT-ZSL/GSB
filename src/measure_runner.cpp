#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

#include <chrono>
#include <fcntl.h>
#include <cstdlib>
#include <iostream>
#include <vector>

int main(int argc, char** argv) {
    if (argc < 2) {
        std::cerr << "usage: measure-runner COMMAND [ARGS...]\n";
        return 2;
    }

    std::vector<char*> arguments;
    arguments.reserve(static_cast<std::size_t>(argc));
    for (int i = 1; i < argc; ++i) {
        arguments.push_back(argv[i]);
    }
    arguments.push_back(nullptr);

    const auto started = std::chrono::steady_clock::now();
    const pid_t child = fork();
    if (child < 0) {
        std::perror("fork");
        return 2;
    }

    if (child == 0) {
        const int null_descriptor = open("/dev/null", O_WRONLY);
        if (null_descriptor >= 0) {
            dup2(null_descriptor, STDOUT_FILENO);
            dup2(null_descriptor, STDERR_FILENO);
            if (null_descriptor > STDERR_FILENO) {
                close(null_descriptor);
            }
        }
        execvp(arguments[0], arguments.data());
        std::perror("execvp");
        _exit(127);
    }

    int status = 0;
    struct rusage usage {};
    if (wait4(child, &status, 0, &usage) < 0) {
        std::perror("wait4");
        return 2;
    }
    const auto finished = std::chrono::steady_clock::now();
    const double elapsed_ms =
        std::chrono::duration<double, std::milli>(finished - started).count();

    if (!WIFEXITED(status) || WEXITSTATUS(status) != 0) {
        std::cerr << "measured command failed; wait status=" << status << '\n';
        return 1;
    }

    std::cout << "{\"elapsed_ms\":" << elapsed_ms
              << ",\"max_rss_kb\":" << usage.ru_maxrss << "}\n";
    return 0;
}
