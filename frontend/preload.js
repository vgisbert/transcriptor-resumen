const { contextBridge, ipcRenderer, webUtils } = require('electron');

contextBridge.exposeInMainWorld('api', {
  platform: process.platform,
  getBackendPort: () => ipcRenderer.invoke('get-backend-port'),
  selectDirectory: (defaultPath) => ipcRenderer.invoke('select-directory', defaultPath),
  selectOpenFile: (options) => ipcRenderer.invoke('select-open-file', options),
  selectSaveFile: (options) => ipcRenderer.invoke('select-save-file', options),
  showItemInFolder: (fullPath) => ipcRenderer.invoke('show-item-in-folder', fullPath),
  openPath: (fullPath) => ipcRenderer.invoke('open-path', fullPath),
  getPathForFile: (file) => {
    try {
      if (webUtils && typeof webUtils.getPathForFile === 'function') {
        return webUtils.getPathForFile(file);
      }
    } catch (e) {}
    return file && file.path ? file.path : '';
  }
});
