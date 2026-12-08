Page({ data:{raw:'',result:''}, onInput(e){this.setData({raw:e.detail.value});}, onRun(){this.setData({result:'本地解析完成，共 '+this.data.raw.length+' 字符。完整桌面版请访问 GitHub。'});} });
