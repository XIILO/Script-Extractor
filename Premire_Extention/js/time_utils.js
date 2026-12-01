/*jslint vars: true, plusplus: true, devel: true, nomen: true, indent: 4, maxerr: 50 */
/**
 * TimeUtils Module: Chuyển đổi qua lại giữa mốc thời gian SRT và Miligiây.
 */
(function(window) {
    'use strict';

    var TimeUtils = {
        msToSrtTime: function(ms) {
            ms = Math.max(0, Math.floor(ms));
            var s = Math.floor(ms / 1000) % 60;
            var m = Math.floor(ms / 60000) % 60;
            var h = Math.floor(ms / 3600000);
            var rem = ms % 1000;
            var pad = function(n, z) { z = z || 2; return ('00' + n).slice(-z); };
            return pad(h) + ':' + pad(m) + ':' + pad(s) + ',' + pad(rem, 3);
        },

        srtTimeToMs: function(str) {
            if (!str) return 0;
            var parts = str.split(',').join(':').split('.').join(':').split(':');
            if (parts.length < 4) return 0;
            return (parseInt(parts[0], 10) * 3600000) +
                   (parseInt(parts[1], 10) * 60000) +
                   (parseInt(parts[2], 10) * 1000) +
                   parseInt(parts[3], 10);
        }
    };

    window.TimeUtils = TimeUtils;
})(window);
