const { app, BrowserWindow, ipcMain, dialog, Menu, MenuItem, shell } = require('electron');
const path = require('path');
const fs = require('fs');
const http = require('http');

const BACKEND_PORT = parseInt(process.env.BACKEND_PORT || '8005', 10);

app.commandLine.appendSwitch('enable-blink-features', 'AudioVideoTracks');
app.setName('Transcriptor y Resumen IA');
if (process.platform === 'win32') {
  app.setAppUserModelId('com.antigravity.transcriptor-resumen');
}

function resolveAppIcon() {
  const icoPath = path.join(__dirname, '..', 'assets', 'icon.ico');
  const pngPath = path.join(__dirname, '..', 'assets', 'icon.png');
  if (process.platform === 'win32' && fs.existsSync(icoPath)) return icoPath;
  if (fs.existsSync(pngPath)) return pngPath;
  return undefined;
}

function createWindow() {
  const iconPath = resolveAppIcon();
  const mainWindow = new BrowserWindow({
    width: 1360,
    height: 860,
    minWidth: 1020,
    minHeight: 680,
    icon: iconPath,
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      preload: path.join(__dirname, 'preload.js')
    },
    backgroundColor: '#09090b',
    title: 'Transcriptor y Resumen IA'
  });

  mainWindow.maximize();
  mainWindow.setMenuBarVisibility(false);
  mainWindow.loadFile('index.html');

  mainWindow.on('focus', () => {
    mainWindow.webContents.focus();
  });

  mainWindow.webContents.on('context-menu', (event, params) => {
    const menu = new Menu();
    if (params.isEditable) {
      if (params.dictionarySuggestions && params.dictionarySuggestions.length > 0) {
        params.dictionarySuggestions.forEach((suggestion) => {
          menu.append(new MenuItem({
            label: suggestion,
            click: () => mainWindow.webContents.replaceMisspelling(suggestion)
          }));
        });
        menu.append(new MenuItem({ type: 'separator' }));
      }
      menu.append(new MenuItem({ label: 'Deshacer', role: 'undo' }));
      menu.append(new MenuItem({ label: 'Rehacer', role: 'redo' }));
      menu.append(new MenuItem({ type: 'separator' }));
      menu.append(new MenuItem({ label: 'Cortar', role: 'cut' }));
      menu.append(new MenuItem({ label: 'Copiar', role: 'copy' }));
      menu.append(new MenuItem({ label: 'Pegar', role: 'paste' }));
      menu.append(new MenuItem({ label: 'Eliminar', role: 'delete' }));
      menu.append(new MenuItem({ type: 'separator' }));
      menu.append(new MenuItem({ label: 'Seleccionar todo', role: 'selectAll' }));
      menu.popup(mainWindow);
    } else if (params.selectionText && params.selectionText.trim().length > 0) {
      menu.append(new MenuItem({ label: 'Copiar', role: 'copy' }));
      menu.popup(mainWindow);
    }
  });
}

app.whenReady().then(() => {
  ipcMain.handle('get-backend-port', () => BACKEND_PORT);

  ipcMain.handle('select-directory', async (event, defaultPath) => {
    const result = await dialog.showOpenDialog({
      defaultPath: defaultPath || undefined,
      properties: ['openDirectory']
    });
    if (result.canceled || !result.filePaths.length) return null;
    return result.filePaths[0];
  });

  ipcMain.handle('select-open-file', async (event, options = {}) => {
    const result = await dialog.showOpenDialog({
      properties: ['openFile'],
      filters: options.filters || [
        {
          name: 'Audio y Vídeo',
          extensions: ['mp4', 'mkv', 'mov', 'avi', 'webm', 'mpeg', 'mpg', 'mp3', 'wav', 'm4a', 'flac', 'ogg', 'aac', 'wma', 'opus']
        },
        { name: 'Todos los archivos', extensions: ['*'] }
      ]
    });
    if (result.canceled || !result.filePaths.length) return null;
    return result.filePaths[0];
  });

  ipcMain.handle('select-save-file', async (event, options = {}) => {
    const result = await dialog.showSaveDialog({
      defaultPath: options.defaultPath || 'salida.txt',
      filters: options.filters || [
        { name: 'Texto plano (TXT)', extensions: ['txt'] },
        { name: 'Todos los archivos', extensions: ['*'] }
      ]
    });
    if (result.canceled) return null;
    return result.filePath;
  });

  ipcMain.handle('show-item-in-folder', (event, fullPath) => {
    if (!fullPath) return false;
    try {
      shell.showItemInFolder(path.resolve(fullPath));
      return true;
    } catch (err) {
      console.error('Error en show-item-in-folder:', err);
      return false;
    }
  });

  ipcMain.handle('open-path', async (event, fullPath) => {
    if (!fullPath) return false;
    try {
      await shell.openPath(path.resolve(fullPath));
      return true;
    } catch (err) {
      console.error('Error en open-path:', err);
      return false;
    }
  });

  createWindow();

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('window-all-closed', () => {
  const req = http.request({
    hostname: '127.0.0.1',
    port: BACKEND_PORT,
    path: '/shutdown',
    method: 'POST',
    headers: { 'Content-Length': '0' }
  }, () => {
    if (process.platform !== 'darwin') app.quit();
  });

  req.on('error', () => {
    if (process.platform !== 'darwin') app.quit();
  });

  req.end();

  setTimeout(() => {
    if (process.platform !== 'darwin') app.quit();
  }, 350);
});
