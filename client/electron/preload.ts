import { contextBridge, ipcRenderer } from 'electron';

contextBridge.exposeInMainWorld('desktop', {
  getLocalToken: (): Promise<string> => ipcRenderer.invoke('local-token'),
});
