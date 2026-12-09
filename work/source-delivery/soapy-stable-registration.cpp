/* MIT. App-local SoapyRTLSDR registration that exposes only stable-key IDs. */
#include "SoapyRTLSDR.hpp"
#include "soapy-stable-identity.h"
#include <SoapySDR/Registry.hpp>
#include <string>
#include <vector>

static std::vector<SoapySDR::Kwargs> findStableRTLSDR(const SoapySDR::Kwargs &args)
{
    std::vector<SoapySDR::Kwargs> results;
    const auto requested = args.find("device_key");
    if (requested != args.end() && requested->second.size() != 68) return results;

    const uint32_t count = rtlsdr_get_device_count();
    if (count > 256) return results;
    std::vector<std::string> keyStorage(count);
    std::vector<const char *> keyPointers(count);
    for (uint32_t i = 0; i < count; ++i) {
        char key[69];
        if (frw_rtlsdr_get_device_key(i, key) != 0) return results;
        keyStorage[i] = key;
        keyPointers[i] = keyStorage[i].c_str();
    }

    char manufacturer[256], product[256], serial[256];
    for (uint32_t i = 0; i < count; ++i) {
        const auto &key = keyStorage[i];
        if (frw_rtlsdr_select_key(keyPointers.data(), keyPointers.size(),
                                  key.c_str()) != static_cast<int>(i)) continue;
        if (requested != args.end() && requested->second != key) continue;
        if (rtlsdr_get_device_usb_strings(i, manufacturer, product, serial) != 0)
            continue;
        SoapySDR::Kwargs info;
        info["device_key"] = key;
        info["index"] = std::to_string(i);
        info["serial"] = serial;
        info["product"] = product;
        info["manufacturer"] = manufacturer;
        info["label"] = std::string(rtlsdr_get_device_name(i)) +
                         " :: " + serial + " [" + key + "]";
        results.push_back(info);
    }
    return results;
}

static SoapySDR::Device *makeStableRTLSDR(const SoapySDR::Kwargs &args)
{
    return new SoapyRTLSDR(args);
}

static SoapySDR::Registry registerStableRTLSDR(
    "rtlsdr-stable", &findStableRTLSDR, &makeStableRTLSDR,
    SOAPY_SDR_ABI_VERSION);
