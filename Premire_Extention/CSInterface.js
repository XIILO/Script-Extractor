/**
 * CSInterface - v11.0.0 (Adobe Common Extensibility Platform)
 * Cầu nối giao tiếp giữa CEP Chromium UI và Premiere Pro Host ExtendScript
 */

var CSInterface = function() {};

var SystemPath = {
    USER_DATA: "userData",
    COMMON_FILES: "commonFiles",
    MY_DOCUMENTS: "myDocuments",
    APPLICATION: "application",
    EXTENSION: "extension",
    HOST_APPLICATION: "hostApplication"
};

CSInterface.prototype.evalScript = function(script, callback) {
    if (callback === null || callback === undefined) {
        callback = function(result) {};
    }
    if (window.__adobe_cep__) {
        window.__adobe_cep__.evalScript(script, callback);
    } else {
        callback('{"success":false,"error":"Không phát hiện môi trường Adobe CEP."}');
    }
};

CSInterface.prototype.getSystemPath = function(pathType) {
    if (window.__adobe_cep__) {
        var destination = "all_apps";
        return window.__adobe_cep__.getSystemPath(pathType, destination);
    }
    return "";
};

CSInterface.prototype.closeExtension = function() {
    if (window.__adobe_cep__) {
        window.__adobe_cep__.closeExtension();
    }
};
