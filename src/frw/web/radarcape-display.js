'use strict';

const RadarcapeDisplay = (() => {
  function merge(localRows, snapshot) {
    const rows = Array.isArray(localRows) ? localRows.map(row => ({...row})) : [];
    const prepared = snapshot?.display_aircraft;
    if (!Array.isArray(prepared)) return rows;

    const localByIcao = new Map(rows.filter(row => row && /^[0-9A-F]{6}$/i.test(String(row.icao || '')))
      .map(row => [String(row.icao).toUpperCase(), row]));
    const displayed = new Set(localByIcao.keys());
    for (const record of prepared) {
      if (!record || typeof record !== 'object' || Array.isArray(record)) continue;
      const icao = String(record.icao || '').trim().toUpperCase();
      if (!/^[0-9A-F]{6}$/.test(icao)) continue;
      const local = localByIcao.get(icao);
      if (local) {
        if (record.radarcape_data && typeof record.radarcape_data === 'object') {
          local.radarcape_data = {...record.radarcape_data};
        }
        displayed.add(icao);
      } else if (!displayed.has(icao)) {
        rows.push({...record});
        displayed.add(icao);
      }
    }
    return rows;
  }

  return {merge};
})();

if (typeof module !== 'undefined' && module.exports) module.exports = RadarcapeDisplay;
