/*
 * Helper-only accessor for the exact pinned librtlsdr SetupAPI device order.
 * This fragment is appended to the pinned librtlsdr.c for the helper build,
 * so it can call that file's private List_Devices() without duplicating its
 * VID/PID, WinUSB, interface and composite-device filtering rules.
 * GPL-2.0-or-later, under the same terms as librtlsdr.c.
 */
int frw_rtlsdr_get_device_identity(uint32_t index, uint16_t *vid,
                                   uint16_t *pid, char *path,
                                   size_t path_capacity)
{
    found_device found;
    if (!vid || !pid || !path || path_capacity == 0) return -1;
    memset(&found, 0, sizeof(found));
    if (List_Devices((int)index, &found) < 0 || !found.DevicePath[0]) return -1;
    if (strlen(found.DevicePath) + 1U > path_capacity) return -1;
    *vid = found.vid;
    *pid = found.pid;
    memcpy(path, found.DevicePath, strlen(found.DevicePath) + 1U);
    return 0;
}
