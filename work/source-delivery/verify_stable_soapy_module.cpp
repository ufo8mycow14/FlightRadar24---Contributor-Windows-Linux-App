/* Hardware-free dynamic module registration check. BSL-1.0. */
#include <SoapySDR/Modules.hpp>
#include <SoapySDR/Registry.hpp>
#include <iostream>

int main(int argc, char **argv)
{
    if (argc != 2) return 2;
    const std::string path(argv[1]);
    const std::string error = SoapySDR::loadModule(path);
    if (!error.empty()) {
        std::cerr << "module load failed: " << error << "\n";
        return 1;
    }
    const auto entries = SoapySDR::getLoaderResult(path);
    if (entries.count("rtlsdr-stable") != 1 || !entries.at("rtlsdr-stable").empty()) {
        std::cerr << "stable driver registration is missing or failed\n";
        return 1;
    }
    const auto functions = SoapySDR::Registry::listFindFunctions();
    if (functions.count("rtlsdr-stable") != 1) {
        std::cerr << "stable driver finder is not registered\n";
        return 1;
    }
    std::cout << "PASS: rtlsdr-stable module loaded and registered; no finder or hardware open invoked\n";
    return 0;
}
