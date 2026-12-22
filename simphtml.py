try: from bs4 import BeautifulSoup
except ImportError: print("[Error] BeautifulSoup4 未安装，请叫Agent安装BeautifulSoup4，再使用web相关工具。")

js_optHTML = r'''function optHTML(text_only=false) {
function createEnhancedDOMCopy() {  
  const nodeInfo = new WeakMap();  
  const ignoreTags = ['SCRIPT', 'STYLE', 'NOSCRIPT', 'META', 'LINK', 'COLGROUP', 'COL', 'TEMPLATE', 'PARAM', 'SOURCE'];  
  const ignoreIds = ['ljq-ind'];  
  function cloneNode(sourceNode, keep=false) {  
    if (sourceNode.nodeType === 8 ||   
        (sourceNode.nodeType === 1 && (  
          ignoreTags.includes(sourceNode.tagName) ||   
          (sourceNode.id && ignoreIds.includes(sourceNode.id))  
        ))) {  
      return null;  
    }  
    if (sourceNode.nodeType === 3) return sourceNode.cloneNode(false);  
    const clone = sourceNode.cloneNode(false);
    if ((sourceNode.tagName === 'INPUT' || sourceNode.tagName === 'TEXTAREA') && sourceNode.value) clone.setAttribute('value', sourceNode.value);
    if (sourceNode.tagName === 'INPUT' && (sourceNode.type === 'radio' || sourceNode.type === 'checkbox') && sourceNode.checked) clone.setAttribute('checked', '');
    else if (sourceNode.tagName === 'SELECT' && sourceNode.value) clone.setAttribute('data-selected', sourceNode.value);  
    try { if (sourceNode.matches && sourceNode.matches(':-webkit-autofill')) { clone.setAttribute('data-autofilled', 'true'); if (!sourceNode.value) clone.setAttribute('value', '⚠️受保护-读tmwebdriver_sop的autofill章节提取'); } } catch(e) {}

    const isDropdown = sourceNode.classList?.contains('dropdown-menu') ||   
             /dropdown|menu/i.test(sourceNode.className) || sourceNode.getAttribute('role') === 'menu'; 
    const _ddItems = isDropdown ? sourceNode.querySelectorAll('a, button, [role="menuitem"], li').length : 0;
    const isSmallDropdown = _ddItems > 0 && _ddItems <= 7 && sourceNode.textContent.length < 500;  

    const childNodes = [];  
    for (const child of sourceNode.childNodes) {  
      const childClone = cloneNode(child, keep || isSmallDropdown);  
      if (childClone) childNodes.push(childClone);  
    }  
    if (sourceNode.tagName === 'IFRAME') {
      try {
        const iDoc = sourceNode.contentDocument || sourceNode.contentWindow?.document;
        if (iDoc && iDoc.body && iDoc.body.children.length > 0) {
          const wrapper = document.createElement('div');
          wrapper.setAttribute('data-iframe-content', sourceNode.src || '');
          for (const ch of iDoc.body.childNodes) {
            const c = cloneNode(ch, keep);
            if (c) wrapper.appendChild(c);
          }
          if (wrapper.childNodes.length) childNodes.push(wrapper);
        }
      } catch(e) {}
    }
    if (sourceNode.shadowRoot) {
      for (const shadowChild of sourceNode.shadowRoot.childNodes) {
        const shadowClone = cloneNode(shadowChild, keep);
        if (shadowClone) childNodes.push(shadowClone);
      }
    }

    const rect = sourceNode.getBoundingClientRect();
    const style = window.getComputedStyle(sourceNode);
    const area = (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity) <= 0)?0:rect.width * rect.height;
    const isVisible = (rect.width > 1 && rect.height > 1 &&   
                  style.display !== 'none' && style.visibility !== 'hidden' &&   
                  parseFloat(style.opacity) > 0 &&  
                  Math.abs(rect.left) < 5000 && Math.abs(rect.top) < 5000) 
                  || isSmallDropdown;  
    const zIndex = style.position !== 'static' ? (parseInt(style.zIndex) || 0) : 0;
  
    let info = {
          rect, area, isVisible, isSmallDropdown, zIndex,
          style: {  
            display: style.display, visibility: style.visibility,  
            opacity: style.opacity, position: style.position
          }};
    
    const nonTextChildren = childNodes.filter(child => child.nodeType !== 3);  
    const hasValidChildren = nonTextChildren.length > 0;  
          
    if (hasValidChildren) {
      const childrenInfos = nonTextChildren.map(c => nodeInfo.get(c)).filter(i => i && i.rect && i.rect.width > 0 && i.rect.height > 0);
      const bgAlpha = (() => {
        const c = style.backgroundColor;
        if (!c || c === 'transparent') return 0;
        const m = c.match(/rgba?\([^)]+,\s*([\d.]+)\)/);
        return m ? parseFloat(m[1]) : 1;
      })();
      const hasVisualBg = bgAlpha > 0.1 || style.backgroundImage !== 'none' || (style.backdropFilter && style.backdropFilter !== 'none') || style.boxShadow !== 'none';
      
      if (!hasVisualBg && childrenInfos.length > 0) {
        // Skip fixed/absolute children when computing parent's merged rect (they're out of flow)
        const flowChildren = childrenInfos.filter(cInfo => cInfo.style && cInfo.style.position !== 'fixed' && cInfo.style.position !== 'absolute');
        if (flowChildren.length > 0) {
          let minL = Infinity, minT = Infinity, maxR = -Infinity, maxB = -Infinity;
          for (const cInfo of flowChildren) {
            minL = Math.min(minL, cInfo.rect.left);
            minT = Math.min(minT, cInfo.rect.top);
            maxR = Math.max(maxR, cInfo.rect.right);
            maxB = Math.max(maxB, cInfo.rect.bottom);
          }
          info.rect = { left: minL, top: minT, right: maxR, bottom: maxB, width: maxR - minL, height: maxB - minT };
          info.area = info.rect.width * info.rect.height;
        } else {
          const maxC = childrenInfos.filter(i => i.isVisible).sort((a, b) => b.area - a.area)[0];
          if (maxC && maxC.area > 10000 && (!isVisible || maxC.area > info.area * 5)) info = maxC;
        }
      }
    }

    if (sourceNode.nodeType === 1 && sourceNode.tagName === 'DIV') {    
      if (!hasValidChildren && !sourceNode.textContent.trim()) return null; 
    }  
    // aria-hidden + not visible = truly hidden (e.g. mobile menus), remove even if has children
    if (sourceNode.getAttribute && sourceNode.getAttribute('aria-hidden') === 'true' && !info.isVisible) {
      return null;
    }
    if (info.isVisible || hasValidChildren || keep) {  
      childNodes.forEach(child => clone.appendChild(child));  
      return clone;  
    }  
    return null;  
  }  
  
  return {  
    domCopy: cloneNode(document.body),  
    getNodeInfo: node => nodeInfo.get(node),  
    isVisible: node => {  
      const info = nodeInfo.get(node);  
      return info && info.isVisible;  
    }  
  };  
}  
const { domCopy, getNodeInfo, isVisible } = createEnhancedDOMCopy();
if (text_only) {
  const blocks = new Set(['DIV','P','H1','H2','H3','H4','H5','H6','LI','TR','SECTION','ARTICLE','HEADER','FOOTER','NAV','BLOCKQUOTE','PRE','HR','BR','DT','DD','FIGCAPTION','DETAILS','SUMMARY']);
  domCopy.querySelectorAll('*').forEach(el => {
    if (blocks.has(el.tagName)) el.insertAdjacentText('beforebegin', '\n');
  });
  domCopy.querySelectorAll('input:not([type=hidden]),textarea,select').forEach(el=>{
    const p=[el.tagName,el.id&&'#'+el.id,el.getAttribute('name')&&'name='+el.getAttribute('name'),el.tagName==='INPUT'&&'type='+(el.getAttribute('type')||'text'),el.getAttribute('placeholder')&&'"'+el.getAttribute('placeholder')+'"',el.getAttribute('data-autofilled')&&'autofilled',el.disabled&&'disabled',el.tagName==='SELECT'&&el.getAttribute('data-selected')&&'="'+el.getAttribute('data-selected')+'"'].filter(Boolean).join(' ');
    el.insertAdjacentText('beforebegin','\n['+p+']\n');
  });
  domCopy.querySelectorAll('button[disabled]').forEach(el=>el.insertAdjacentText('beforebegin','[DISABLED] '));
  return domCopy.textContent;
}
const viewportArea = window.innerWidth * window.innerHeight; 

function analyzeNode(node, pPathType='main') {  
    // 处理非元素节点和叶节点  
    if (node.nodeType !== 1 || !node.children.length) {  
      node.nodeType === 1 && (node.dataset.mark = 'K:leaf');  
      return;  
    }  
    const pathType = (node.dataset.mark === 'K:secondary') ? 'second' : pPathType;  
    const nodeInfoData = getNodeInfo(node);
    if (!nodeInfoData || !nodeInfoData.rect) return;
    const rectn = nodeInfoData.rect; 
    if (rectn.width < window.innerWidth * 0.8 && rectn.height < window.innerHeight * 0.8) return node;
    if (node.tagName === 'TABLE') return;
    const children = Array.from(node.children);  
    if (children.length === 1) {  
      node.dataset.mark = 'K:container';  
      return analyzeNode(children[0], pathType);  
    }  
    if (children.length > 10) return;
    
    // 获取子元素信息并排序  
    const childrenInfo = children.map(child => {  
      const info = getNodeInfo(child) || { rect: {}, style: {} };  
      return { node: child, rect: info.rect, style: info.style, 
          area: info.area, zIndex: (info.zIndex || 0), isVisible: info.isVisible };  
    });
    childrenInfo.sort((a, b) => b.area - a.area);  
    
    // 检测是划分还是覆盖  
    const isOverlay = hasOverlap(childrenInfo);  
    node.dataset.mark = isOverlay ? 'K:overlayParent' : 'K:partitionParent';  
    
    if (isOverlay) handleOverlayContainer(childrenInfo, pathType);  
    else handlePartitionContainer(childrenInfo, pathType);  

    console.log(`${isOverlay ? '覆盖' : '划分'}容器:`, node, `子元素数量: ${children.length}`);  
    console.log('子元素及标记:', children.map(child => ({   
      element: child,   
      mark: child.dataset.mark || '无',  
      info: getNodeInfo ? getNodeInfo(child) : undefined  
    })));  
    for (const child of children)  
      if (!child.dataset.mark || child.dataset.mark[0] !== 'R') analyzeNode(child, pathType);  
  }  
  
  // 处理划分容器  
  function handlePartitionContainer(childrenInfo, pathType) {  
    childrenInfo.sort((a, b) => b.area - a.area);
    const totalArea = childrenInfo.reduce((sum, item) => sum + item.area, 0);  
    console.log(childrenInfo[0].area / totalArea);
    const hasMainElement = childrenInfo.length >= 1 &&   
                          (childrenInfo[0].area / totalArea > 0.5) &&   
                          (childrenInfo.length === 1 || childrenInfo[0].area > childrenInfo[1].area * 2);  
    if (hasMainElement) {  
      childrenInfo[0].node.dataset.mark = 'K:main';
      for (let i = 1; i < childrenInfo.length; i++) {  
        const child = childrenInfo[i];  
        let className = (child.node.getAttribute('class') || '').toLowerCase();
        let isSecondary = containsButton(child.node);
        if (className.includes('nav')) isSecondary = true;
        if (className.includes('breadcrumbs')) isSecondary = true;
        if (className.includes('header') && className.includes('table')) isSecondary = true;
        if (child.node.innerHTML.trim().replace(/\s+/g, '').length < 500) isSecondary = true;
        if (child.node.textContent.trim().length > 200) isSecondary = true;  // P3: 有实质文本内容则保留
        if (child.style.visibility === 'hidden') isSecondary = false;
        if (isSecondary) child.node.dataset.mark = 'K:secondary';  
        else child.node.dataset.mark = 'K:nonEssential';  
      }  
    } else {  
      return; // relaxed: skip equalmany filtering, list truncation handles token budget
      const uniqueClassNames = new Set(childrenInfo.map(item => item.node.getAttribute('class') || '')).size;  
      const highClassNameVariety = uniqueClassNames >= childrenInfo.length * 0.8;  
      if (pathType !== 'main' && highClassNameVariety && childrenInfo.length > 5) {
        childrenInfo.forEach(child => child.node.dataset.mark = 'R:equalmany');  
      } else {
        childrenInfo.forEach(child => child.node.dataset.mark = 'K:equal');  
      }
    }  
  }  

  function containsButton(container) {  
    const hasStandardButton = container.querySelector('button, input[type="button"], input[type="submit"], [role="button"]') !== null;  
    if (hasStandardButton) return true;  
    const hasClassButton = container.querySelector('[class*="-btn"], [class*="-button"], .button, .btn, [class*="btn-"]') !== null;  
    return hasClassButton;  
  }   
  
  function handleOverlayContainer(childrenInfo, pathType) {  
    // elementFromPoint ground truth: 让浏览器告诉我们谁在视觉最上层
    const _efp = document.elementFromPoint(window.innerWidth/2, window.innerHeight/2);
    if (_efp) { let _el = _efp; while (_el) { const _h = childrenInfo.find(c => c.node.id && c.node.id === _el.id); if (_h) { _h.zIndex = 9999; break; } _el = _el.parentElement; } }
    const sorted = [...childrenInfo].sort((a, b) => b.zIndex - a.zIndex);  
    console.log('排序后的子元素:', sorted);
    if (sorted.length === 0) return;  
    
    const top = sorted[0];  
    const rect = top.rect;  
    const topNode = top.node; 
    const isComplex = top.node.querySelectorAll('input, select, textarea, button, a, [role="button"]').length >= 1;  

    const textContent = topNode.textContent?.trim() || '';  
    const textLength = textContent.length;  
    const hasLinks = topNode.querySelectorAll('a').length > 0;  
    const isMostlyText = textLength > 7 && !hasLinks;  

    const centerDiff = Math.abs((rect.left + rect.width/2) - window.innerWidth/2) / window.innerWidth;  
    const minDimensionRatio = Math.min(rect.width / window.innerWidth, rect.height / window.innerHeight);  
    const maxDimensionRatio = Math.max(rect.width / window.innerWidth, rect.height / window.innerHeight);  
    const isNearTop = rect.top < 50;  
    const isDialog = (top.node.querySelector('iframe') || top.node.querySelector('button') || top.node.querySelector('input')) && centerDiff < 0.3;

    if (isComplex && centerDiff < 0.2 && 
        ((minDimensionRatio > 0.2 && rect.width/window.innerWidth < 0.98) || minDimensionRatio > 0.95)) {  
      top.node.dataset.mark = 'K:mainInteractive';  
       sorted.slice(1).forEach(e => {
          if ((parseInt(e.zIndex)||0) <= (parseInt(sorted[0].zIndex)||0)) {
              e.node.dataset.mark = 'R:covered';
          } else {
              e.node.dataset.mark = 'K:noncovered';
          }
      });
    } else {
      if (isComplex && isNearTop && maxDimensionRatio > 0.4 && top.isVisible) {
        top.node.dataset.mark = 'K:topBar';
      } else if (isMostlyText || isComplex || isDialog) {  
        topNode.dataset.mark = 'K:messageContent'; 
      } else {  
        topNode.dataset.mark = 'R:floatingAd'; 
      }  
      const rest = sorted.slice(1);  
      rest.length && (!hasOverlap(rest) ? handlePartitionContainer(rest, pathType) : handleOverlayContainer(rest, pathType));  
    } 
  }  
    
  function hasOverlap(items) {  
    return items.some((a, i) =>   
      items.slice(i+1).some(b => {  
        const r1 = a.rect, r2 = b.rect;  
        if (!r1.width || !r2.width || !r1.height || !r2.height) {return false;}
        const epsilon = 1;
        const x1 = r1.x !== undefined ? r1.x : r1.left;
        const y1 = r1.y !== undefined ? r1.y : r1.top;
        const x2 = r2.x !== undefined ? r2.x : r2.left;
        const y2 = r2.y !== undefined ? r2.y : r2.top;
        return !(x1 + r1.width <= x2 + epsilon || x1 >= x2 + r2.width - epsilon || 
            y1 + r1.height <= y2 + epsilon || y1 >= y2 + r2.height - epsilon
        );
      })
    );  
}

// Hoist top 1-2 deep fixed dialogs to body level for overlay detection
const _fc = [...domCopy.querySelectorAll('*')].filter(el => {
  if (el.parentNode === domCopy) return false;
  const info = getNodeInfo(el);
  if (!info?.rect || info.style.position !== 'fixed') return false;
  const r = info.rect, cover = (r.width * r.height) / viewportArea;
  const cd = Math.abs((r.left + r.width/2) - window.innerWidth/2) / window.innerWidth;
  return cover > 0.15 && cover < 1.0 && cd < 0.3 && el.querySelector('button, input, a, [role="button"], iframe');
}).filter((el, _, arr) => !arr.some(o => o !== el && o.contains(el)))
  .sort((a, b) => (getNodeInfo(b).rect.width * getNodeInfo(b).rect.height) - (getNodeInfo(a).rect.width * getNodeInfo(a).rect.height))
  .slice(0, 2);
_fc.forEach(el => { const r = getNodeInfo(el).rect; console.log('[simphtml] Hoisted fixed dialog:', el.tagName + (el.id ? '#'+el.id : '') + (el.className ? '.'+String(el.className).split(' ')[0] : ''), Math.round(r.width)+'x'+Math.round(r.height), Math.round(100*r.width*r.height/viewportArea)+'%'); el.parentNode.removeChild(el); domCopy.appendChild(el); });
const result = analyzeNode(domCopy); 
domCopy.querySelectorAll('[data-mark^="R:"]').forEach(el=>el.parentNode?.removeChild(el));  
let root = domCopy;  
while (root.children.length === 1) {  
  root = root.children[0];  
}  
for (let ii = 0; ii < 3; ii++) {
  root.querySelectorAll('div').forEach(div => (!div.textContent.trim() && div.children.length === 0) && div.remove());
}
root.querySelectorAll('[data-mark]').forEach(e => e.removeAttribute('data-mark'));  
root.removeAttribute('data-mark');
root.querySelectorAll('iframe').forEach(f => {
  if (f.children.length) {
    const d = document.createElement('div');
    for (const a of f.attributes) d.setAttribute(a.name, a.value);
    d.setAttribute('data-tag', 'iframe');
    while (f.firstChild) d.appendChild(f.firstChild);
    f.parentNode.replaceChild(d, f);
  }
});
return root.outerHTML;
    }
optHTML()'''

js_findMainList = r'''function findMainList(startElement = null) {
        const root = startElement || document.body;
        const MIN_CHILDREN = 8;
        const MAX_CONTAINERS = 20;

        // 全局扫描：收集候选容器，按 l1 + l2*0.1 排序（l2=孙子元素数，捕获表格等多层结构）
        const candidates = [];
        const allEls = root.querySelectorAll('*');
        for (const node of allEls) {
            if (node.closest('svg')) continue;
            const l1 = node.children.length;
            if (l1 < 5) continue;
            let l2 = 0;
            for (const child of node.children) l2 += child.children.length;
            const score = l1 + l2 * 0.1;
            if (score >= MIN_CHILDREN) candidates.push({node, score});
        }
        candidates.sort((a, b) => b.score - a.score);
        const toProcess = candidates.slice(0, MAX_CONTAINERS).map(c => c.node);

        // 对每个容器找候选组并评分
        let allCandidates = [];
        for (const container of toProcess) {
            const topGroups = findTopGroups(container, 3);
            for (const groupInfo of topGroups) {
                const items = findMatchingElements(container, groupInfo.selector);
                if (items.length >= 5) {
                    const score = scoreContainer(container, items) + groupInfo.score;
                    if (score >= 30) {
                        allCandidates.push({ container, selector: groupInfo.selector, items, score });
                    }
                }
            }
        }

        // 按分数降序排列
        allCandidates.sort((a, b) => b.score - a.score);

        // 去重：移除与更高分候选重叠超50%的结果
        const kept = [];
        for (const cand of allCandidates) {
            let dominated = false;
            for (const k of kept) {
                if (k.container.contains(cand.container) || cand.container.contains(k.container)) {
                    const kSet = new Set(k.items);
                    const overlap = cand.items.filter(it => kSet.has(it)).length;
                    if (overlap > cand.items.length * 0.5) { dominated = true; break; }
                }
            }
            if (!dominated) kept.push(cand);
        }

        function describeResult(container, items, selector, score) {
            if(container&&!container.id)container.id='_ljq'+(window._lci=(window._lci||0)+1);
            const cTag = container ? container.tagName : null;
            const cId = container ? (container.id || '') : '';
            const cClass = container ? (String(container.className || '').trim()) : '';
            const result = {
                containerTag: cTag, containerId: cId, containerClass: cClass,
                itemCount: items.length,
            };
            let prefix = '';
            if (cId) prefix = '#' + CSS.escape(cId);
            if (selector) result.selector = prefix ? (prefix + ' > ' + selector) : selector;
            if (score !== undefined) result.score = score;
            if (items.length > 0) {
                result.firstItemPreview = items[0].outerHTML.substring(0, 200);
                result.itemTags = items.slice(0, 10).map(el => el.tagName + (el.className ? '.' + String(el.className).trim().split(/\s+/)[0] : ''));
            }
            return result;
        }

        if (kept.length === 0) return [];

        return kept.map(c => describeResult(c.container, c.items, c.selector, c.score));
    }
    
    function findTopGroups(container, limit) {
        const children = Array.from(container.children).filter(c => !c.closest('svg'));
        const totalChildren = children.length;
        if (totalChildren < 3) return [];

        const minGroupSize = Math.max(3, Math.floor(totalChildren * 0.2));
        const groups = [];

        // 统计标签和类名
        const tagFreq = {}, classFreq = {}, tagMap = {}, classMap = {};

        children.forEach(child => {
            // 统计标签
            const tag = child.tagName.toLowerCase();
            if (tag === "td") return;
            tagFreq[tag] = (tagFreq[tag] || 0) + 1;
            if (!tagMap[tag]) tagMap[tag] = [];
            tagMap[tag].push(child);

            // 统计类名
            if (child.className) {
                child.className.trim().split(/\s+/).forEach(cls => {
                    if (cls) {
                        classFreq[cls] = (classFreq[cls] || 0) + 1;
                        if (!classMap[cls]) classMap[cls] = [];
                        classMap[cls].push(child);
                    }
                });
            }
        });

        // 评分函数
        const scoreGroup = (selector, elements) => {
            const coverage = elements.length / totalChildren;
            let specificity = selector.startsWith('.')
            ? (0.6 + (selector.match(/\./g).length - 1) * 0.1) // 类选择器
            : (selector.includes('.')
               ? (0.7 + (selector.match(/\./g).length) * 0.1) // 标签+类
               : 0.3); // 纯标签
            return (coverage * 0.5) + (specificity * 0.5);
        };

        // 添加标签组
        Object.keys(tagFreq).forEach(tag => {
            if (tag !== "div" && tagFreq[tag] >= minGroupSize) {
                groups.push({
                    selector: tag,
                    elements: tagMap[tag],
                    score: scoreGroup(tag, tagMap[tag]) - 0.5
                });
            }
        });

        // 添加类组
        Object.keys(classFreq).forEach(cls => {
            if (classFreq[cls] >= minGroupSize) {
                const selector = '.' + CSS.escape(cls);
                groups.push({
                    selector,
                    elements: classMap[cls],
                    score: scoreGroup(selector, classMap[cls])
                });
            }
        });
        // 添加标签+类组合
        const topTags = Object.keys(tagFreq).filter(t => tagFreq[t] >= minGroupSize).slice(0, 3);
        const topClasses = Object.keys(classFreq).filter(c => classFreq[c] >= minGroupSize).sort((a, b) => classFreq[b] - classFreq[a]).slice(0, 3);

        // 标签+类
        topTags.forEach(tag => {
            topClasses.forEach(cls => {
                const elements = children.filter(el =>
                                                 el.tagName.toLowerCase() === tag &&
                                                 el.className && el.className.split(/\s+/).includes(cls)
                                                );

                if (elements.length >= minGroupSize) {
                    const selector = tag + '.' + CSS.escape(cls);
                    groups.push({selector, elements, score: scoreGroup(selector, elements)});
                }
            });
        });

        // 多类组合
        for (let i = 0; i < topClasses.length; i++) {
            for (let j = i + 1; j < topClasses.length; j++) {
                const elements = children.filter(el =>
                                                 el.className && el.className.split(/\s+/).includes(topClasses[i]) && el.className.split(/\s+/).includes(topClasses[j]));

                if (elements.length >= minGroupSize) {
                    const selector = '.' + CSS.escape(topClasses[i]) + '.' + CSS.escape(topClasses[j]);
                    groups.push({selector, elements,score: scoreGroup(selector, elements)});
                }
            }
        }
        // 返回得分最高的N个组
        return groups.sort((a, b) => b.score - a.score).slice(0, limit);
    }

    function findMatchingElements(container, selector) {
        try {
            return Array.from(container.querySelectorAll(selector));
        } catch (e) {
            // 处理无效选择器
            console.error('Invalid selector:', selector, e);
            return [];
        }
    }

    function scoreContainer(container, items) {
        if (!container || items.length < 3) return 0;
        // 1. 计算基础面积数据
        const containerRect = container.getBoundingClientRect();
        const containerArea = containerRect.width * containerRect.height;
        if (containerArea < 10000) return 0; // 容器太小

        // 收集列表项面积数据
        const itemAreas = [];
        let totalItemArea = 0;
        let visibleItems = 0;

        items.forEach(item => {
            const rect = item.getBoundingClientRect();
            const area = rect.width * rect.height;
            if (area > 0) {
                totalItemArea += area;
                itemAreas.push(area);
                visibleItems++;
            }
        });
        // 如果可见项太少，返回低分
        if (visibleItems < 3) return 0;
        // 防止异常值：确保面积不超过容器
        totalItemArea = Math.min(totalItemArea, containerArea * 0.98);
        const areaRatio = totalItemArea / containerArea;
        // 3. 计算各项评分 - 使用线性插值而非阶梯
        // 3.2 面积比评分 - 最多40分，连续曲线
        // 使用sigmoid函数让评分更平滑
        const areaScore = 40 / (1 + Math.exp(-12 * (areaRatio - 0.4)));

        // 3.3 均匀性评分 - 最多20分，连续曲线
        let uniformityScore = 0;
        if (itemAreas.length >= 3) {
            const mean = itemAreas.reduce((sum, area) => sum + area, 0) / itemAreas.length;
            const variance = itemAreas.reduce((sum, area) => sum + Math.pow(area - mean, 2), 0) / itemAreas.length;
            const cv = mean > 0 ? Math.sqrt(variance) / mean : 1;
            // 指数衰减函数，cv越小分数越高
            uniformityScore = 20 * Math.exp(-2.5 * cv);
        }

        const baseScore = Math.log2(visibleItems) * 5 + Math.floor(visibleItems / 5) * 0.25;
        const rawCountScore = Math.min(40, baseScore);
        const countScore = rawCountScore * Math.max(0.1, uniformityScore / 20);

        // 3.4 容器尺寸评分 - 最多15分，连续曲线
        const viewportArea = window.innerWidth * window.innerHeight;
        const containerViewportRatio = containerArea / viewportArea;
        const sizeScore = 2 * (1 - 1/(1 + Math.exp(-10 * (containerViewportRatio - 0.25))));  

        let layoutScore = 0;
        if (items.length >= 3) {
            // 坐标分组并计算行列数
            const uniqueRows = new Set(items.map(item => Math.round(item.getBoundingClientRect().top / 5) * 5)).size;
            const uniqueCols = new Set(items.map(item => Math.round(item.getBoundingClientRect().left / 5) * 5)).size;
            // 如果是单行或单列，直接给满分；否则评估网格质量
            if (uniqueRows === 1 || uniqueCols === 1) { layoutScore = 20;
            } else {
                const coverage = Math.min(1, items.length / (uniqueRows * uniqueCols));
                const efficiency = Math.max(0, 1 - (uniqueRows + uniqueCols) / (2 * items.length));
                layoutScore = 20 * (0.7 * coverage + 0.3 * efficiency);
            }
        }

        // 总分 - 仍然保持100分左右的总分
        const totalScore = countScore + areaScore + uniformityScore + layoutScore + sizeScore;

        if (totalScore > 100)
            console.log(container, {
                total: totalScore.toFixed(2),
                count: countScore.toFixed(2),
                areaRatio: areaRatio.toFixed(2),
                area: areaScore.toFixed(2),
                uniformity: uniformityScore.toFixed(2),
                size: sizeScore.toFixed(2),
                layout: layoutScore.toFixed(2)
            });

        return totalScore;
    }'''

def optimize_html_for_tokens(html):  
    if type(html) is str: soup = BeautifulSoup(html, 'html.parser')  
    else: soup = html
    for svg in soup.find_all('svg'):
        svg.clear(); svg.attrs = {}
    [tag.attrs.pop('style', None) for tag in soup.find_all(True)]  
    for tag in soup.find_all(True):  
        if tag.has_attr('src'):  
            if tag['src'].startswith('data:'): tag['src'] = '__img__'  
            elif len(tag['src']) > 30: tag['src'] = '__url__'  
        if tag.has_attr('href') and len(tag['href']) > 30: tag['href'] = '__link__'  
        if tag.has_attr('action') and len(tag['action']) > 30: tag['action'] = '__url__'
        for a in ('value', 'title', 'alt'):
            if tag.has_attr(a) and isinstance(tag[a], str) and len(tag[a]) > 100: tag[a] = tag[a][:50] + ' ...'
        for attr in list(tag.attrs.keys()):  
            if attr not in ['id', 'class', 'name', 'src', 'href', 'alt', 'value', 'type', 'placeholder',
                          'disabled', 'checked', 'selected', 'readonly', 'required', 'multiple',
                          'role', 'aria-label', 'aria-expanded', 'aria-hidden', 'contenteditable',
                          'title', 'for', 'action', 'method', 'target', 'colspan', 'rowspan']:  
                if attr.startswith('data-v'): tag.attrs.pop(attr, None)
                elif attr.startswith('data-') and isinstance(tag[attr], str) and len(tag[attr]) > 20:  
                    tag[attr] = '__data__'  
                elif not attr.startswith('data-'): tag.attrs.pop(attr, None)  
    return soup


temp_monitor_js = """function startStrMonitor(interval) {  
        if (window._tm && window._tm.id) clearInterval(window._tm.id);  
        window._tm = {extract: () => {  
            const texts = new Set(), walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);  
            let node, t, s; while (node = walker.nextNode())   
                ((t = node.textContent.trim()) && t.length > 10 && !(s = t.substring(0, 20)).includes('_')) && texts.add(s);  
            return texts;  
        }}; 
        window._tm.init = window._tm.extract();  
        window._tm.all = new Set();  
        window._tm.id = setInterval(() => window._tm.extract().forEach(t => window._tm.all.add(t)), interval);  
    }  
    startStrMonitor(450);  
"""  
def start_temp_monitor(driver):  
    try: driver.execute_js(temp_monitor_js)
    except: pass

def _exec_js_maybe_skip_grace(driver, js):
    # Internal read-only RPC fast path: TMWebDriver.execute_js(skip_new_tab_grace=True) tells the
    # extension bridge (background.js handleWsExec) to skip the fixed 200ms newTab grace period and
    # the per-tab chrome.tabs.get collection. Only pure-DOM-read RPCs (baseline / visible-settle /
    # optHTML / stopStrMonitor collect) use this; action RPCs keep the full grace so target=_blank
    # clicks are still reported. Duck-typed via signature inspection: stubs or drivers w/o the kwarg
    # fall back to the plain call, so their behavior is unchanged.
    try:
        import inspect
        if 'skip_new_tab_grace' in inspect.signature(driver.execute_js).parameters:
            return driver.execute_js(js, skip_new_tab_grace=True)
    except Exception:
        pass
    return driver.execute_js(js)


def get_temp_texts(driver):  
    js = """function stopStrMonitor() {  
        if (!window._tm) return [];  
        clearInterval(window._tm.id);  
        const final = window._tm.extract();  
        const newlySeen = [...window._tm.all].filter(t => !window._tm.init.has(t));
        let result;
        if (newlySeen.length < 8) {
            result = newlySeen;
        } else {
            result = newlySeen.filter(t => !final.has(t));
        }
        delete window._tm;  
        return result;  
        }  
        stopStrMonitor();  
    """  
    try: return list(set(_exec_js_maybe_skip_grace(driver, js).get('data', [])))
    except Exception as e: 
        print(e)
        return []
    
import time, re, os
def get_main_block(driver, extra_js="", text_only=False): 
    page = _exec_js_maybe_skip_grace(driver, f"{extra_js}\n{js_optHTML}\nreturn optHTML({str(text_only).lower()});").get('data', '')
    if text_only:
        page = re.sub(r' {2,}', ' ', page)           # 连续空格→单空格
        page = re.sub(r'^ +', '', page, flags=re.M)   # 去行首空格
        page = re.sub(r'(\n\s*){3,}', '\n\n', page)   # 3+空行→1空行
        return page.strip()
    return page

def find_changed_elements(before_html, after_html):
    before_soup = BeautifulSoup(before_html, 'html.parser')
    after_soup = BeautifulSoup(after_html, 'html.parser')
    def direct_text(el):
        return ''.join(t.strip() for t in el.find_all(string=True, recursive=False)).strip()
    def get_sig(el):
        attrs = {k:v for k,v in el.attrs.items() if k != 'data-track-id'}
        return f"{el.name}:{attrs}:{direct_text(el)}"
    def build_sigs(soup):
        result = {}
        for el in soup.find_all(True):
            sig = get_sig(el)
            result.setdefault(sig, []).append(el)
        return result
    before_sigs, after_sigs = build_sigs(before_soup), build_sigs(after_soup)
    changed = []
    for sig, els in after_sigs.items():
        if sig not in before_sigs: changed.extend(els)
        elif len(els) > len(before_sigs[sig]): changed.extend(els[:len(els) - len(before_sigs[sig])])
    if len(changed) == 0 and str(before_soup) != str(after_soup):
        before_els, after_els = before_soup.find_all(True), after_soup.find_all(True)
        for i in range(min(len(before_els), len(after_els))):
            if get_sig(before_els[i]) != get_sig(after_els[i]): changed.append(after_els[i])
    # 变化边界: parent不在changed中的元素
    cids = set(id(el) for el in changed)
    boundaries = [el for el in changed if el.parent is None or id(el.parent) not in cids]
    top = max(boundaries, key=lambda el: len(str(el))) if boundaries else None
    result = {"changed": len(changed)}
    if top:
        h = str(top)
        result["top_change"] = h if len(h) <= 2000 else h[:2000] + '...[TRUNCATED]'
    return result

def get_html(driver, cutlist=False, maxchars=35000, instruction="", extra_js="", text_only=False):
    if cutlist: rr = driver.execute_js(js_findMainList + "return findMainList(document.body);").get('data', [])
    page = get_main_block(driver, extra_js=extra_js, text_only=text_only)
    if text_only: return page
    soup = optimize_html_for_tokens(page)
    for div in soup.select('div[data-tag="iframe"]'):
        div.name = 'iframe'; del div['data-tag']
    html = str(soup)
    if not cutlist: return html
    lists = rr if isinstance(rr, list) else ([rr] if isinstance(rr, dict) and rr.get('selector') else [])
    if lists: print(f"[cutlist] Found {len(lists)} list(s): {[e.get('selector','?') if isinstance(e,dict) else '?' for e in lists]}")
    for entry in lists:
        sel = entry.get('selector') if isinstance(entry, dict) else None
        if not sel: continue
        try: items = soup.select(sel)
        except Exception: print(f'[cutlist] skip invalid selector: {sel}'); continue
        if len(items) < 5: continue
        total_len = sum(len(str(it)) for it in items)
        avg_len = total_len / len(items)
        print(f"[cutlist]   '{sel}': {len(items)} items, avg {avg_len:.0f} chars, total {total_len}, if keep 3, save ~{total_len - 3 * avg_len:.0f} chars")
        if avg_len < 200 or (avg_len < 700 and total_len < 2500): continue
        hit = [it for it in items if instruction and instruction.strip() and instruction in it.get_text(" ",strip=True)]
        keep = hit[:6] if hit else items[:3]
        removed = [it for it in items if it not in keep]
        sample_texts = []
        for rm in removed[:5]:
            txt = rm.get_text(" ", strip=True)[:40]
            if txt: sample_texts.append(txt)
        hint_parts = [f'[FAKE ELEMENT] {len(removed)} more items hidden, selector: "{sel}"']
        if sample_texts: hint_parts.append('Hidden items: ' + ','.join(f'"{t}"' for t in sample_texts))
        hint_tag = soup.new_tag("div")
        hint_tag.string = ' '.join(hint_parts)
        if keep: keep[-1].insert_after(hint_tag)
        for it in removed: it.decompose()
    ss = str(optimize_html_for_tokens(soup)) if lists else html
    print(f"[get_html] Result: {len(html)} -> {len(ss)} chars after cutlist ({100-len(ss)*100//len(html)}% saved)")
    if len(ss) > maxchars: ss = str(smart_truncate(soup, maxchars))
    return ss

def smart_truncate(soup, budget, _depth=0):
    """原地截断 soup 使其接近 budget 字符。
    策略：穿透单子元素找分叉点；top3 能扛住 over 则按比例分担，否则从尾部删子元素。"""
    CUT_THRESHOLD = 8000  # 小于此值直接去尾，大于则继续递归找分叉点
    indent = '  ' * _depth
    def cut(ele, keep):
        from bs4 import NavigableString
        s = str(ele)
        over = len(s) - keep
        if over <= 0: return
        # 保护 FAKE ELEMENT 提示标签
        protected = [c.extract() for c in ele.find_all(lambda tag: tag.string and '[FAKE ELEMENT]' in tag.string)]
        s = str(ele)
        over = len(s) - keep
        if over <= 0:
            for p in protected: ele.append(p)
            return
        marker = f' [TRUNCATED {over//1000}k chars]'
        inner = ele.decode_contents()
        tag_overhead = len(s) - len(inner)
        inner_keep = max(keep - tag_overhead - len(marker), 0)
        ele.clear()
        if inner_keep > 0:
            ele.append(BeautifulSoup(inner[:inner_keep], 'html.parser'))
        ele.append(NavigableString(marker))
        for p in protected: ele.append(p)
    total = len(str(soup))
    if total <= budget: return soup
    kids = [(c, len(str(c))) for c in soup.children if c.name and not (c.string and '[FAKE ELEMENT]' in c.string)]
    if not kids: return soup
    selflen = total - sum(l for _, l in kids)
    remaining_budget = max(budget - selflen, 0)
    tag = getattr(soup, 'name', '?')
    print(f'{indent}[smart_truncate] <{tag}> total={total} budget={budget} selflen={selflen} kids={len(kids)}')
    # === 1 kid: 穿透 ===
    if len(kids) == 1:
        print(f'{indent}  -> single child, recurse into <{kids[0][0].name}>')
        smart_truncate(kids[0][0], remaining_budget, _depth)
        return soup
    over = sum(l for _, l in kids) - remaining_budget
    if over <= 0: return soup
    # 看 top 3 能否承担 over
    ranked = sorted(range(len(kids)), key=lambda i: kids[i][1], reverse=True)
    tops = list(ranked[:min(3, len(ranked))])
    top_total = sum(kids[i][1] for i in tops)
    if top_total < over:
        # === top 3 扛不住，从尾部删子元素 ===
        removed = 0
        removed_count = 0
        while kids and removed < over:
            c, l = kids.pop(); c.decompose()
            removed += l; removed_count += 1
        print(f'{indent}  -> tail-cut: removed {removed_count} children ({removed//1000}k chars) from end')
        return soup
    # === top 2-3 按比例分担 ===
    # 过滤掉太小的 kid（不到最大的 10%），让大的全扛
    max_size = kids[ranked[0]][1]
    filtered = [i for i in tops if kids[i][1] >= max_size * 0.1]
    filtered_total = sum(kids[i][1] for i in filtered)
    if filtered_total >= over:
        tops, top_total = filtered, filtered_total
    # 先打印所有分配计划
    actions = []
    for i in tops:
        c, l = kids[i]
        share = int(over * l / top_total)
        new_keep = l - share
        print(f'{indent}  -> <{c.name}> {l} -> {new_keep} (share={share})')
        actions.append((c, l, new_keep))
    # 再统一执行
    for c, l, new_keep in actions:
        if new_keep <= 0: c.decompose()
        elif new_keep > CUT_THRESHOLD: smart_truncate(c, new_keep, _depth + 1)
        else: cut(c, new_keep)
    return soup

def _wej_finalize_html(page):
    # Round-1 fast-collect helper. Mirrors get_html's Python-side finalize
    # (optimize_html_for_tokens + iframe-div->iframe + str) so MEGA2's captured
    # h1 is processed identically to the legacy get_html path. Pure Python; no RPC.
    soup = optimize_html_for_tokens(page)
    for div in soup.select('div[data-tag="iframe"]'):
        div.name = 'iframe'; del div['data-tag']
    return str(soup)


def _wej_build_mega2():
    # Round-1 fast-collect: capture transients (stopStrMonitor) AND the post-action
    # page snapshot (optHTML(false)) in a SINGLE execute_js RPC, replacing the legacy
    # get_temp_texts (RPC3) + get_html's optHTML JS (RPC4-JS). stopStrMonitor body is
    # verbatim from get_temp_texts; optHTML comes from js_optHTML (same concatenation
    # get_main_block uses). The final line starts with 'return', so background.js
    # routes it through the AsyncFunction channel and the whole object is serialized.
    # Returns the JS source string. Raises nothing; callers guard with try/except.
    return (
        "function stopStrMonitor() {\n"
        "    if (!window._tm) return [];\n"
        "    clearInterval(window._tm.id);\n"
        "    const final = window._tm.extract();\n"
        "    const newlySeen = [...window._tm.all].filter(t => !window._tm.init.has(t));\n"
        "    let result;\n"
        "    if (newlySeen.length < 8) {\n"
        "        result = newlySeen;\n"
        "    } else {\n"
        "        result = newlySeen.filter(t => !final.has(t));\n"
        "    }\n"
        "    delete window._tm;\n"
        "    return result;\n"
        "}\n"
        + js_optHTML + "\n"
        + "let __wejTr = stopStrMonitor();\n"
        + "let __wejH1 = optHTML(false);\n"
        + "return {__wejTr: __wejTr, __wejH1: __wejH1};"
    )


# === Round-4: visible-tab adaptive settle + baseline visibility ===
# Module-level tunables for the in-page settle (consumed by _wej_build_settle_collect).
_WEJ_SETTLE_CAP_MS = 2000     # hard deadline; allows 500-1200ms fetch/XHR + quiet window
_WEJ_SETTLE_QUIET_MS = 300    # settle once the DOM has been quiet this long

# Idempotent in-page fetch/XHR tracker for in-flight gating + AX 4xx/5xx summary.
# Never tracks EventSource (SSE) to avoid burning capMs on persistent streams.
# Never throws; on any error falls back silently to native fetch/XHR and DOM-only settle.
_WEJ_NET_INSTALL_JS = r"""(function () {
  try {
    if (window.__gaNet && window.__gaNet.__installed) {
      window.__gaNet.resetErrs();
      return;
    }
    var pending = new Set();
    var errs = [];
    var MAX_ERRS = 5;
    function _path(u) {
      try {
        var s = (u && typeof u === 'object' && 'url' in u) ? String(u.url || '') : String(u || '');
        var p = new URL(s, location.href).pathname;
        return p.slice(0, 120);
      } catch (e) {
        return String(u || '').split('?')[0].split('#')[0].slice(0, 120);
      }
    }
    function _recErr(method, url, status) {
      if (errs.length >= MAX_ERRS) errs.shift();
      errs.push({ method: String(method || 'GET').toUpperCase(), path: _path(url), status: status });
    }
    function _start() { var tok = {}; pending.add(tok); return tok; }
    function _end(tok) { if (tok) pending.delete(tok); }
    var net = {
      __installed: true,
      pendingCount: function () { return pending.size; },
      resetErrs: function () { errs = []; },
      drainErrs: function () { var out = errs.slice(); errs = []; return out; }
    };
    if (typeof window.fetch === 'function') {
      var origFetch = window.fetch;
      window.fetch = function (input, init) {
        var tok = _start();
        var method = (init && init.method) || (input && typeof input === 'object' && input.method) || 'GET';
        var url = (input && typeof input === 'object' && 'url' in input) ? input.url : input;
        return origFetch.apply(this, arguments).then(
          function (res) {
            try { if (res && res.status >= 400) _recErr(method, url, res.status); } catch (e) {}
            _end(tok);
            return res;
          },
          function (err) {
            try { _recErr(method, url, 'ERR'); } catch (e) {}
            _end(tok);
            throw err;
          }
        );
      };
    }
    var OrigXHR = window.XMLHttpRequest;
    if (OrigXHR && OrigXHR.prototype && OrigXHR.prototype.open && OrigXHR.prototype.send) {
      var origOpen = OrigXHR.prototype.open;
      var origSend = OrigXHR.prototype.send;
      OrigXHR.prototype.open = function (method, url) {
        try { this.__gaMeta = { method: method, path: _path(url) }; this.__gaReq = null; this.__gaNetFailed = false; } catch (e) {}
        return origOpen.apply(this, arguments);
      };
      OrigXHR.prototype.send = function () {
        var self = this, tok = null;
        try {
          tok = _start();
          self.__gaReq = tok;
          self.__gaNetFailed = false;
          self.addEventListener('error', function () { self.__gaNetFailed = true; });
          self.addEventListener('timeout', function () { self.__gaNetFailed = true; });
          self.addEventListener('loadend', function () {
            try {
              if (self.__gaReq) { _end(self.__gaReq); self.__gaReq = null; }
              var meta = self.__gaMeta || { method: 'GET', path: '' };
              if (self.status >= 400) _recErr(meta.method, meta.path, self.status);
              else if (self.__gaNetFailed) _recErr(meta.method, meta.path, 'ERR');
            } catch (e) {}
          });
        } catch (e) { _end(tok); }
        return origSend.apply(this, arguments);
      };
    }
    window.__gaNet = net;
  } catch (e) {}
})();"""


def _wej_baseline(driver):
    # Round-4 baseline: ONE execute_js RPC capturing BOTH the pre-action snapshot
    # (optHTML(false), with temp_monitor_js prepended exactly as get_main_block does) AND
    # document.hidden. The optHTML(false) finalize is byte-identical to get_html's
    # cutlist=False path (get_main_block -> _wej_finalize_html), so last_html is unchanged;
    # __vis lets execute_js_rich pick visible-settle vs hidden-legacy BEFORE sleep(1).
    # Returns (last_html, visibility). visibility is True/False from document.hidden, or
    # None if the page did not report a boolean. Raises on RPC/shape failure; the caller
    # falls back to the legacy get_html baseline (which leaves visibility None).
    js = (_WEJ_NET_INSTALL_JS + "\n" + temp_monitor_js + "\n" + js_optHTML + "\n"
          + "return {__h1: optHTML(false), __vis: document.hidden};")
    resp = _exec_js_maybe_skip_grace(driver, js)
    d = resp.get('data') if isinstance(resp, dict) else None
    if not (isinstance(d, dict) and '__h1' in d):
        raise ValueError('baseline shape unexpected: %r' % (type(d).__name__,))
    vis = d.get('__vis')
    visibility = vis if isinstance(vis, bool) else None
    return _wej_finalize_html(d.get('__h1') or ''), visibility


def _wej_settle_js():
    # In-page DOM settle as a Promise: MutationObserver + interval + deadline, mirroring the
    # observer + periodic check + hard timeout pattern. Resolves
    # {settled, waited_ms, mutations} once the DOM has been quiet for quietMs (no mutations
    # since the last one), or at the capMs deadline -- whichever comes first. Never rejects;
    # always resolves so the collect that follows in the same RPC always runs.
    return (
        "function _wejSettle(capMs, quietMs) {\n"
        "  return new Promise((resolve) => {\n"
        "    const t0 = Date.now();\n"
        "    let mutations = 0, last = t0, done = false, mo = null, iv = null, to = null;\n"
        "    const finish = (settled) => {\n"
        "      if (done) return; done = true;\n"
        "      try { if (mo) mo.disconnect(); } catch (e) {}\n"
        "      try { if (iv) clearInterval(iv); } catch (e) {}\n"
        "      try { if (to) clearTimeout(to); } catch (e) {}\n"
        "      let _inF = 0;\n"
        "      try { _inF = (window.__gaNet && window.__gaNet.pendingCount) ? window.__gaNet.pendingCount() : 0; } catch (e) {}\n"
        "      resolve({ settled: settled, waited_ms: Date.now() - t0, mutations: mutations, in_flight_end: _inF });\n"
        "    };\n"
        "    try {\n"
        "      mo = new MutationObserver(() => { mutations++; last = Date.now(); });\n"
        "      mo.observe(document.documentElement, { childList: true, subtree: true, characterData: true, attributes: true });\n"
        "    } catch (e) {}\n"
        "    iv = setInterval(() => {\n"
        "      let _inF = 0;\n"
        "      try { _inF = (window.__gaNet && window.__gaNet.pendingCount) ? window.__gaNet.pendingCount() : 0; } catch (e) {}\n"
        "      if (_inF > 0) { last = Date.now(); return; }\n"
        "      if (Date.now() - last >= quietMs) finish(true);\n"
        "    }, 50);\n"
        "    to = setTimeout(() => finish(false), capMs);\n"
        "  });\n"
        "}"
    )


def _wej_build_settle_collect(cap_ms=None, quiet_ms=None):
    # Round-4 visible-tab settle+collect JS. Same collect body as _wej_build_mega2
    # (stopStrMonitor + optHTML(false) + return {__wejTr,__wejH1}) but PREPENDS an awaited
    # in-page settle (_wejSettle, cap<=_WEJ_SETTLE_CAP_MS). ONE RPC replaces the blind
    # sleep(1) + separate MEGA2 RPC for VISIBLE tabs. The final line starts with 'return' ->
    # background.js AsyncFunction channel -> top-level await works (bridge awaits promises,
    # verified empirically). Returns the JS source string; raises nothing.
    if cap_ms is None: cap_ms = _WEJ_SETTLE_CAP_MS
    if quiet_ms is None: quiet_ms = _WEJ_SETTLE_QUIET_MS
    return (
        "function stopStrMonitor() {\n"
        "    if (!window._tm) return [];\n"
        "    clearInterval(window._tm.id);\n"
        "    const final = window._tm.extract();\n"
        "    const newlySeen = [...window._tm.all].filter(t => !window._tm.init.has(t));\n"
        "    let result;\n"
        "    if (newlySeen.length < 8) {\n"
        "        result = newlySeen;\n"
        "    } else {\n"
        "        result = newlySeen.filter(t => !final.has(t));\n"
        "    }\n"
        "    delete window._tm;\n"
        "    return result;\n"
        "}\n"
        + js_optHTML + "\n"
        + _wej_settle_js() + "\n"
        + "const __settle = await _wejSettle(%d, %d);\n" % (int(cap_ms), int(quiet_ms))
        + "let __wejTr = stopStrMonitor();\n"
        + "let __wejH1 = optHTML(false);\n"
        + "let __netErrs = []; try { if (window.__gaNet && window.__gaNet.drainErrs) __netErrs = window.__gaNet.drainErrs(); } catch (e) {}\n"
        + "return {__wejTr: __wejTr, __wejH1: __wejH1, __settle: __settle, __netErrs: __netErrs};"
    )


def _wej_visible_settle(driver, last_html, rr, newTabs, cap_ms=None, quiet_ms=None):
    # Round-4 visible-tab fast path. ONE execute_js RPC: in-page settle (MutationObserver
    # quiet-period, cap<=1000ms) THEN collect transients + post-action HTML (same body as
    # MEGA2). Replaces the blind sleep(1) + MEGA2 for VISIBLE tabs; same RPC count, no probe.
    # Populates rr['transients']/rr['diff'] (plus rr['settle'] telemetry) and returns rr on
    # success; returns None on ANY failure so the caller falls through to the exact legacy
    # sleep(1)+MEGA2 path (zero regression on failure). last_html None -> None immediately.
    if last_html is None:
        return None
    try:
        js = _wej_build_settle_collect(cap_ms=cap_ms, quiet_ms=quiet_ms)
        resp = _exec_js_maybe_skip_grace(driver, js)
        d = resp.get('data') if isinstance(resp, dict) else None
        if not (isinstance(d, dict) and '__wejTr' in d and '__wejH1' in d):
            return None
        _tr = list(set(d.get('__wejTr') or []))
        _cur = _wej_finalize_html(d.get('__wejH1') or '')
        diff_data = find_changed_elements(last_html, _cur)
        change_count = diff_data.get('changed', 0)
        top_change = diff_data.get('top_change', '')
        diff_summary = f"DOM变化量: {change_count}"
        if top_change: diff_summary += f"\n最显著变化:\n{top_change}"
        if change_count == 0 and not _tr and len(newTabs) == 0:
            diff_summary += " (页面无变化)"
            rr['suggestion'] = "页面无明显变化"
        _settle = d.get('__settle')
        if isinstance(_settle, dict):
            rr['settle'] = _settle
            _in_flight_end = _settle.get('in_flight_end') or 0
            if _settle.get('settled') is False and _in_flight_end > 0:
                diff_summary += f"\n[提示: 仍有 {int(_in_flight_end)} 个异步请求未完成，页面可能仍在加载]"
        _raw_errs = d.get('__netErrs')
        if isinstance(_raw_errs, list) and _raw_errs:
            _net_errs = []
            for _e in _raw_errs[-5:]:
                if isinstance(_e, dict):
                    _net_errs.append(f"{_e.get('method', 'GET')} {_e.get('path', '')} -> {_e.get('status', 'ERR')}")
            if _net_errs:
                rr['net_errors'] = _net_errs
                diff_summary += "\n[net_err] " + "; ".join(_net_errs)
        rr['transients'] = _tr
        rr['diff'] = diff_summary
        return rr
    except Exception:
        return None



# ===== __ga helper & multi-phase support (injected before every script phase) =====
import base64, json
_GA_PHASES_MARKER = "// @ga-after-nav"
_GA_PROBE_JS = ("return {url: String(location.href), origin: String(location.origin || ''), readyState: String(document.readyState), title: String(document.title || '')};")
_GA_HELPERS_JS = r"""/* __ga helper — injected by execute_js_rich before user JS. */
var __ga = (function () {
  var CDP_WHITELIST = {
    "Emulation.setFocusEmulationEnabled": 1,
    "Input.dispatchMouseEvent": 1,
    "Input.insertText": 1,
    "Input.dispatchKeyEvent": 1,
    "Page.captureScreenshot": 1,
    "DOM.getDocument": 1,
    "DOM.querySelector": 1,
    "DOM.setFileInputFiles": 1
  };
  /* name -> [key, code, vk, text, shiftText] */
  var KEY_DEFS = {
    Enter: ["Enter", "Enter", 13, "\r", null],
    Tab: ["Tab", "Tab", 9, null, null],
    Escape: ["Escape", "Escape", 27, null, null],
    Backspace: ["Backspace", "Backspace", 8, null, null],
    Delete: ["Delete", "Delete", 46, null, null],
    Insert: ["Insert", "Insert", 45, null, null],
    ArrowUp: ["ArrowUp", "ArrowUp", 38, null, null],
    ArrowDown: ["ArrowDown", "ArrowDown", 40, null, null],
    ArrowLeft: ["ArrowLeft", "ArrowLeft", 37, null, null],
    ArrowRight: ["ArrowRight", "ArrowRight", 39, null, null],
    Space: [" ", "Space", 32, " ", " "],
    Home: ["Home", "Home", 36, null, null],
    End: ["End", "End", 35, null, null],
    PageUp: ["PageUp", "PageUp", 33, null, null],
    PageDown: ["PageDown", "PageDown", 34, null, null],
    Shift: ["Shift", "ShiftLeft", 16, null, null],
    Control: ["Control", "ControlLeft", 17, null, null],
    Alt: ["Alt", "AltLeft", 18, null, null],
    Meta: ["Meta", "MetaLeft", 91, null, null],
    F1: ["F1", "F1", 112, null, null],
    F2: ["F2", "F2", 113, null, null],
    F3: ["F3", "F3", 114, null, null],
    F4: ["F4", "F4", 115, null, null],
    F5: ["F5", "F5", 116, null, null],
    F6: ["F6", "F6", 117, null, null],
    F7: ["F7", "F7", 118, null, null],
    F8: ["F8", "F8", 119, null, null],
    F9: ["F9", "F9", 120, null, null],
    F10: ["F10", "F10", 121, null, null],
    F11: ["F11", "F11", 122, null, null],
    F12: ["F12", "F12", 123, null, null],
    Plus: ["+", "Equal", 187, "+", "+"],
    Minus: ["-", "Minus", 189, "-", "_"],
    Comma: [",", "Comma", 188, ",", "<"],
    Period: [".", "Period", 190, ".", ">"],
    Slash: ["/", "Slash", 191, "/", "?"],
    Semicolon: [";", "Semicolon", 186, ";", ":"],
    Quote: ["'", "Quote", 222, "'", "\""],
    Backtick: ["`", "Backquote", 192, "`", "~"],
    BracketLeft: ["[", "BracketLeft", 219, "[", "{"],
    BracketRight: ["]", "BracketRight", 221, "]", "}"],
    Backslash: ["\\", "Backslash", 220, "\\", "|"]
  };

  /* ===== action auto-wait defaults ===== */
  var ACTION_WAIT_DEFAULT_MS = 1000;
  var ACTION_WAIT_MAX_MS = 30000;
  var ACTION_POLL_DEFAULT_MS = 100;

  /* ===== errors (kind: transient | permanent) ===== */
  function gaError(message, kind, code) {
    var e = new Error(message);
    e.kind = kind || "transient";
    if (code) e.code = code;
    return e;
  }

  /* ===== composed tree (Shadow DOM / slot) ===== */
  function _isElement(node) {
    return !!(node && node.nodeType === 1);
  }
  function _tagOf(el) {
    return el && el.tagName ? String(el.tagName).toUpperCase() : "";
  }
  function _isSlot(el) {
    return _tagOf(el) === "SLOT";
  }
  function composedParent(node) {
    if (!node) return null;
    if (node.assignedSlot) return node.assignedSlot;
    var p = node.parentNode;
    if (!p) return null;
    if (p.nodeType === 11) return p.host || null;
    return p.nodeType === 1 ? p : null;
  }
  function composedChildNodes(node) {
    if (!node) return [];
    if (_isSlot(node) && typeof node.assignedNodes === "function") {
      var assigned = node.assignedNodes({ flatten: true });
      if (assigned && assigned.length) return Array.prototype.slice.call(assigned);
      return Array.prototype.slice.call(node.childNodes || []);
    }
    if (node.shadowRoot) return Array.prototype.slice.call(node.shadowRoot.childNodes || []);
    return Array.prototype.slice.call(node.childNodes || []);
  }
  function composedChildren(node) {
    var out = [];
    var nodes = composedChildNodes(node);
    for (var i = 0; i < nodes.length; i++) if (_isElement(nodes[i])) out.push(nodes[i]);
    return out;
  }
  function isComposedDescendant(ancestor, node) {
    if (!ancestor || !node) return false;
    var cur = node;
    var guard = 0;
    while (cur && guard++ < 1000) {
      if (cur === ancestor) return true;
      cur = composedParent(cur);
    }
    return false;
  }
  function _composedContains(ancestor, node) {
    return ancestor === node || isComposedDescendant(ancestor, node);
  }
  /* ===== same-origin iframe helpers ===== */
  function _isFrameEl(el) {
    var t = _tagOf(el);
    return t === "IFRAME" || t === "FRAME";
  }
  function _docOf(el) {
    var d = null;
    try { d = (el && el.ownerDocument) ? el.ownerDocument : null; } catch (_) { d = null; }
    return d || ((typeof document !== "undefined") ? document : null);
  }
  function _winOf(el) {
    var d = _docOf(el);
    var w = null;
    try { w = d && d.defaultView; } catch (_) { w = null; }
    return w || ((typeof window !== "undefined") ? window : null);
  }
  function _frameInfo(iframeEl) {
    try {
      var d = iframeEl.contentDocument;
      if (d && d.documentElement) return { kind: "same", doc: d, win: d.defaultView || iframeEl.contentWindow || null };
      if (!d) {
        var w = iframeEl.contentWindow;
        if (w) {
          try {
            if (w.document && w.document.documentElement) return { kind: "same", doc: w.document, win: w };
          } catch (_) {}
        }
      }
    } catch (_) {}
    return { kind: "cross" };
  }
  function _frameChain(el) {
    var els = [];
    var offX = 0, offY = 0;
    var doc = _docOf(el);
    var topDoc = (typeof document !== "undefined") ? document : null;
    var guard = 0;
    while (doc && doc !== topDoc && guard++ < 16) {
      var w = null;
      try { w = doc.defaultView; } catch (_) { w = null; }
      var fe = w && w.frameElement;
      if (!fe) break;
      els.push(fe);
      try {
        var r = fe.getBoundingClientRect();
        if (r) { offX += Number(r.left) + (Number(fe.clientLeft) || 0); offY += Number(r.top) + (Number(fe.clientTop) || 0); }
      } catch (_) {}
      doc = _docOf(fe);
    }
    return { els: els, offX: offX, offY: offY };
  }
  function _frameLabel(iframeEl) {
    var t = "";
    try {
      if (iframeEl.getAttribute) {
        t = iframeEl.getAttribute("title") || iframeEl.getAttribute("aria-label") || iframeEl.getAttribute("name") || iframeEl.getAttribute("id") || "";
      }
    } catch (_) { t = ""; }
    t = _collapseWs(t);
    return t || "iframe";
  }
  function _frameSrc(iframeEl) {
    var s = "";
    try { if (iframeEl.getAttribute) s = iframeEl.getAttribute("src") || ""; } catch (_) { s = ""; }
    if (!s && iframeEl && iframeEl.srcdoc != null) s = "srcdoc";
    return String(s || "");
  }
  function _frameNode(iframeEl, forceAbsorb) {
    if (!iframeEl || _isHidden(iframeEl)) return null;
    var label = _frameLabel(iframeEl);
    var src = _frameSrc(iframeEl);
    var attrs = [];
    if (src) attrs.push("src=" + _quote(_truncate(src, 120)));
    var info = _frameInfo(iframeEl);
    if (info.kind === "cross") {
      attrs.push("cross-origin");
      return { kind: "iframe", name: label, attrs: attrs, children: [],
               el: { __gaCrossOrigin: true, _frameEl: iframeEl, isConnected: true }, _dom: iframeEl };
    }
    attrs.push("same-origin");
    var kids = [];
    try {
      var doc = info.doc;
      var body = doc.body || doc.documentElement;
      if (body) kids = _snapCollect(body, !!forceAbsorb, !!forceAbsorb);
    } catch (_) { kids = []; }
    return { kind: "iframe", name: label, attrs: attrs, children: kids, el: null, _dom: iframeEl };
  }
  function _countCrossOriginFrames() {
    var n = 0;
    var seen = [];
    var roots = [document];
    var guard = 0;
    while (roots.length && guard++ < 64) {
      var root = roots.shift();
      if (!root || seen.indexOf(root) >= 0) continue;
      seen.push(root);
      var frames = [];
      try { frames = root.querySelectorAll("iframe, frame") || []; } catch (_) { frames = []; }
      for (var i = 0; i < frames.length; i++) {
        var fe = frames[i];
        if (!_isFrameEl(fe)) continue;
        var info = _frameInfo(fe);
        if (info.kind === "cross") n++;
        else roots.push(info.doc);
      }
    }
    return n;
  }
  function queryAllComposed(selector) {
    var out = [];
    var seen = [];
    var roots = [document];
    var guard = 0;
    while (roots.length && guard++ < 200) {
      var root = roots.shift();
      var list;
      try {
        list = root.querySelectorAll(selector);
      } catch (e) {
        throw gaError("invalid selector: " + (e && e.message), "permanent");
      }
      for (var i = 0; i < list.length; i++) {
        var el = list[i];
        if (seen.indexOf(el) < 0) { seen.push(el); out.push(el); }
      }
      var hosts;
      try { hosts = root.querySelectorAll("*"); } catch (_) { hosts = []; }
      for (var j = 0; j < hosts.length; j++) {
        if (hosts[j] && hosts[j].shadowRoot && roots.indexOf(hosts[j].shadowRoot) < 0) {
          roots.push(hosts[j].shadowRoot);
        }
      }
      var frames;
      try { frames = root.querySelectorAll("iframe, frame"); } catch (_) { frames = []; }
      for (var f = 0; f < frames.length; f++) {
        var fe = frames[f];
        if (!fe || !_isFrameEl(fe)) continue;
        var fi = _frameInfo(fe);
        if (fi.kind === "same" && roots.indexOf(fi.doc) < 0 && seen.indexOf(fi.doc) < 0) {
          roots.push(fi.doc);
        }
      }
    }
    return out;
  }

  /* ===== short ref registry (versioned, persisted on window.__gaSession) ===== */
  function _gaBindSession() {
    var w = (typeof window !== "undefined") ? window : null;
    if (!w) return { schema: 1, version: 0, refs: Object.create(null) };
    var s = w.__gaSession;
    if (s && s.schema === 1 && typeof s.version === "number" && s.refs && typeof s.refs === "object") {
      return s;
    }
    s = { schema: 1, version: 0, refs: Object.create(null) };
    try {
      Object.defineProperty(w, "__gaSession", {
        value: s, writable: true, configurable: true, enumerable: false
      });
    } catch (_) {
      try { w.__gaSession = s; } catch (__) {}
    }
    return s;
  }
  var _refs = _gaBindSession();
  function parseRef(sel) {
    if (typeof sel !== "string") return null;
    var s = sel.trim();
    var m = /^(?:@|ref=)?(e\d+)$/i.exec(s);
    if (m) return m[1].toLowerCase();
    m = /^\[\s*ref\s*=\s*["']?(e\d+)["']?\s*\]$/i.exec(s);
    if (m) return m[1].toLowerCase();
    return null;
  }
  function _resolveRef(refId) {
    var map = _refs.refs;
    var has = map && Object.prototype.hasOwnProperty.call(map, refId);
    if (!has) {
      var msg = _refs.version === 0
        ? ("stale ref: " + refId + " (snapshot v0: no snapshot in this document yet; call __ga.snapshot())")
        : ("stale ref: " + refId + " (snapshot v" + _refs.version + " no longer valid; re-run __ga.snapshot())");
      throw gaError(msg, "transient", "ref_unknown");
    }
    var el = map[refId];
    if (el && el.__gaCrossOrigin) {
      var csrc = "";
      try { csrc = _frameSrc(el._frameEl); } catch (_) {}
      throw gaError("ref @" + refId + " points to a cross-origin iframe" + (csrc ? " (" + csrc + ")" : "") +
                    ": same-origin access is not possible; use snapshot to inspect the top document only",
                    "permanent", "cross_origin_iframe");
    }
    if (!el || !el.isConnected) {
      throw gaError("stale ref: " + refId + " (snapshot v" + _refs.version +
                    " no longer valid; re-run __ga.snapshot())", "transient", "ref_detached");
    }
    return el;
  }

  /* ===== disabled: native inheritance + aria-disabled inheritance ===== */
  var NATIVE_DISABLE_TAGS = { BUTTON: 1, INPUT: 1, SELECT: 1, TEXTAREA: 1, OPTION: 1, OPTGROUP: 1, FIELDSET: 1 };
  var ARIA_DISABLED_ROLES = {
    application: 1, button: 1, checkbox: 1, columnheader: 1, combobox: 1, grid: 1, gridcell: 1,
    group: 1, link: 1, listbox: 1, menu: 1, menubar: 1, menuitem: 1, menuitemcheckbox: 1,
    menuitemradio: 1, option: 1, radio: 1, radiogroup: 1, row: 1, rowheader: 1, scrollbar: 1,
    searchbox: 1, separator: 1, slider: 1, spinbutton: 1, switch: 1, tab: 1, tablist: 1,
    textbox: 1, toolbar: 1, tree: 1, treegrid: 1, treeitem: 1
  };
  function _inFirstLegend(fieldset, el) {
    var kids = fieldset.children || [];
    var legend = null;
    for (var i = 0; i < kids.length; i++) {
      if (_tagOf(kids[i]) === "LEGEND") { legend = kids[i]; break; }
    }
    if (!legend) return false;
    var cur = el;
    var guard = 0;
    while (cur && guard++ < 1000) {
      if (cur === legend) return true;
      if (cur === fieldset) return false;
      cur = composedParent(cur);
    }
    return false;
  }
  function _hasNativeDisabled(el) {
    if (!_isElement(el)) return false;
    if (el.getAttribute && el.getAttribute("disabled") !== null) return true;
    var node = el;
    var guard = 0;
    while (node && guard++ < 1000) {
      if (_isElement(node)) {
        var tag = _tagOf(node);
        if (NATIVE_DISABLE_TAGS[tag]) {
          if (node.disabled === true) return true;
          try { if (node.matches && node.matches(":disabled")) return true; } catch (_) {}
        }
        if (tag === "FIELDSET" && node.getAttribute && node.getAttribute("disabled") !== null) {
          if (!_inFirstLegend(node, el)) return true;
        }
      }
      node = composedParent(node);
    }
    return false;
  }
  function _implicitRole(el) {
    if (!_isElement(el)) return "";
    var explicit = el.getAttribute ? el.getAttribute("role") : null;
    if (explicit && String(explicit).trim()) return String(explicit).trim().split(/\s+/)[0].toLowerCase();
    var tag = _tagOf(el);
    if (tag === "BUTTON" || tag === "SUMMARY") return "button";
    if (tag === "A") return (el.hasAttribute && el.hasAttribute("href")) ? "link" : "";
    if (tag === "INPUT") {
      var t = String(el.type || "text").toLowerCase();
      if (t === "hidden") return "";
      if (t === "checkbox") return "checkbox";
      if (t === "radio") return "radio";
      if (t === "button" || t === "submit" || t === "reset" || t === "image") return "button";
      if (t === "range") return "slider";
      if (t === "number") return "spinbutton";
      if (t === "search") return "searchbox";
      return "textbox";
    }
    if (tag === "TEXTAREA") return "textbox";
    if (tag === "SELECT") return (el.multiple || Number(el.size) > 1) ? "listbox" : "combobox";
    if (tag === "OPTION") return "option";
    if (/^H[1-6]$/.test(tag)) return "heading";
    if (tag === "IMG") return "img";
    if (tag === "NAV") return "navigation";
    if (tag === "MAIN") return "main";
    if (tag === "HEADER") return "banner";
    if (tag === "FOOTER") return "contentinfo";
    if (tag === "UL" || tag === "OL") return "list";
    if (tag === "LI") return "listitem";
    if (tag === "TABLE") return "table";
    if (tag === "TR") return "row";
    if (tag === "TD") return "cell";
    if (tag === "TH") return "columnheader";
    if (tag === "FORM") return "form";
    if (el.isContentEditable) return "textbox";
    return "";
  }
  function _hasAriaDisabledOwner(el) {
    var node = el;
    var guard = 0;
    while (node && guard++ < 1000) {
      if (_isElement(node)) {
        var role = _implicitRole(node);
        if (role && ARIA_DISABLED_ROLES[role]) return node;
      }
      node = composedParent(node);
    }
    return null;
  }
  function _isAriaDisabled(el) {
    var owner = _hasAriaDisabledOwner(el);
    if (!owner) return false;
    var node = owner;
    var guard = 0;
    while (node && guard++ < 1000) {
      if (_isElement(node) && node.getAttribute) {
        var v = node.getAttribute("aria-disabled");
        if (v !== null) {
          var lv = String(v).trim().toLowerCase();
          if (lv === "true") return true;
          if (lv === "false") return false;
        }
      }
      node = composedParent(node);
    }
    return false;
  }
  function _isInteractive(el) {
    if (!_isElement(el)) return false;
    var tag = _tagOf(el);
    if (tag === "BUTTON" || tag === "A" || tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA" ||
        tag === "OPTION" || tag === "SUMMARY" || tag === "LABEL") return true;
    if (el.isContentEditable) return true;
    var role = _implicitRole(el);
    if (role && ARIA_DISABLED_ROLES[role]) return true;
    if (el.getAttribute) {
      if (el.getAttribute("onclick") !== null) return true;
      var ti = el.getAttribute("tabindex");
      if (ti !== null && Number(ti) >= 0) return true;
    }
    return false;
  }
  function _labelControl(label) {
    if (!_isElement(label) || _tagOf(label) !== "LABEL") return null;
    if (label.control) return label.control;
    var forId = label.getAttribute ? label.getAttribute("for") : null;
    var ldoc = _docOf(label);
    if (forId && ldoc && ldoc.getElementById) {
      var c = ldoc.getElementById(forId);
      if (c) return c;
    }
    var stack = composedChildren(label);
    while (stack.length) {
      var n = stack.shift();
      var t = _tagOf(n);
      if (t === "INPUT" || t === "SELECT" || t === "TEXTAREA" || t === "BUTTON") return n;
      stack = composedChildren(n).concat(stack);
    }
    return null;
  }
  function _labelAllowsTarget(label, target) {
    var ctrl = _labelControl(label);
    if (!ctrl) return false;
    return ctrl === target || _composedContains(ctrl, target) || _composedContains(label, target);
  }

  /* ===== hit testing (shadow-piercing) ===== */
  function describeHitTarget(el) {
    if (!el) return "nothing";
    if (el.nodeType === 3) return "#text";
    var s = String(el.tagName || "unknown").toLowerCase();
    if (el.id) s += "#" + el.id;
    var cls = "";
    try {
      cls = (typeof el.className === "string") ? el.className : (el.getAttribute ? (el.getAttribute("class") || "") : "");
    } catch (_) {}
    cls = String(cls || "").trim();
    if (cls) s += "." + cls.split(/\s+/).slice(0, 3).join(".");
    if (el.getAttribute) {
      var role = el.getAttribute("role");
      if (role) s += '[role="' + role + '"]';
    }
    var txt = "";
    try { txt = _collapseWs(el.innerText || el.textContent || ""); } catch (_) {}
    if (txt) s += ' "' + txt.slice(0, 40) + '"';
    return s;
  }
  function _resolveSlotHit(slot, x, y) {
    var assigned = [];
    try {
      assigned = slot.assignedElements ? Array.prototype.slice.call(slot.assignedElements({ flatten: true }) || []) : [];
    } catch (_) { assigned = []; }
    for (var i = 0; i < assigned.length; i++) {
      var r = assigned[i].getBoundingClientRect ? assigned[i].getBoundingClientRect() : null;
      if (r && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom) return assigned[i];
    }
    return assigned.length ? assigned[0] : null;
  }
  function _hitInDoc(doc, x, y, depth) {
    var roots = [doc];
    var guard = 0;
    var top = null;
    while (roots.length && guard++ < 64) {
      var root = roots.shift();
      var list = [];
      try {
        if (typeof root.elementsFromPoint === "function") {
          list = Array.prototype.slice.call(root.elementsFromPoint(x, y) || []);
        } else if (typeof root.elementFromPoint === "function") {
          var one = root.elementFromPoint(x, y);
          if (one) list = [one];
        }
      } catch (_) { list = []; }
      if (!list.length) break;
      top = list[0];
      if (top && top.shadowRoot) { roots = [top.shadowRoot]; continue; }
      break;
    }
    if (top && _isSlot(top)) top = _resolveSlotHit(top, x, y) || top;
    if (top && depth < 8 && _isFrameEl(top)) {
      var fi = _frameInfo(top);
      if (fi.kind === "same") {
        var r = null;
        try { r = top.getBoundingClientRect(); } catch (_) { r = null; }
        if (r) {
          var lx = x - (Number(r.left) + (Number(top.clientLeft) || 0));
          var ly = y - (Number(r.top) + (Number(top.clientTop) || 0));
          var inner = _hitInDoc(fi.doc, lx, ly, depth + 1);
          if (inner) return inner;
        }
      }
    }
    return top;
  }
  function hitElementAtPoint(x, y) {
    return _hitInDoc(document, x, y, 0);
  }
  function _isHitAllowed(target, hit) {
    if (!hit) return false;
    if (hit === target) return true;
    var tchain = _frameChain(target);
    for (var fi = 0; fi < tchain.els.length; fi++) {
      if (tchain.els[fi] === hit) return true;
    }
    if (isComposedDescendant(target, hit)) return true;
    if (isComposedDescendant(hit, target) && _isInteractive(hit)) return true;
    var node = hit;
    var guard = 0;
    while (node && guard++ < 100) {
      if (_tagOf(node) === "LABEL") {
        if (_labelAllowsTarget(node, target)) return true;
        break;
      }
      node = composedParent(node);
    }
    return false;
  }
  function _clipToViewport(r, win) {
    win = win || ((typeof window !== "undefined") ? window : null);
    var vw = Number(win && win.innerWidth) || 0;
    var vh = Number(win && win.innerHeight) || 0;
    var rRight = (r.right != null) ? r.right : r.left + r.width;
    var rBottom = (r.bottom != null) ? r.bottom : r.top + r.height;
    var l = Math.max(0, r.left);
    var t = Math.max(0, r.top);
    var rr = Math.min(vw, rRight);
    var bb = Math.min(vh, rBottom);
    var w = Math.max(0, rr - l);
    var h = Math.max(0, bb - t);
    return { left: l, top: t, width: w, height: h, area: w * h };
  }

  /* ===== semantic snapshot + stable short refs ===== */
  var INTERACTIVE_ROLES = {
    button: 1, link: 1, textbox: 1, searchbox: 1, checkbox: 1, radio: 1, combobox: 1,
    listbox: 1, option: 1, slider: 1, spinbutton: 1, switch: 1, tab: 1, menuitem: 1,
    menuitemcheckbox: 1, menuitemradio: 1, treeitem: 1
  };
  var SEMANTIC_ROLES = {
    heading: 1, img: 1, navigation: 1, main: 1, banner: 1, contentinfo: 1, list: 1,
    listitem: 1, table: 1, row: 1, cell: 1, columnheader: 1, rowheader: 1, form: 1,
    dialog: 1, alert: 1, status: 1, region: 1, article: 1, complementary: 1, search: 1,
    tablist: 1, tabpanel: 1, menu: 1, menubar: 1, toolbar: 1, tree: 1, treegrid: 1, grid: 1
  };
  var _SKIP_TAGS = { SCRIPT: 1, STYLE: 1, NOSCRIPT: 1, TEMPLATE: 1, HEAD: 1, META: 1, LINK: 1, TITLE: 1, BASE: 1, IFRAME: 1, SVG: 1, CANVAS: 1 };
  var SNAPSHOT_DEFAULT_MAX_NODES = 400;
  var SNAPSHOT_DEFAULT_MAX_CHARS = 20000;

  function _collapseWs(s) {
    return String(s == null ? "" : s).replace(/\s+/g, " ").trim();
  }
  function _truncate(s, n) {
    s = String(s == null ? "" : s);
    return s.length > n ? s.slice(0, n - 1) + "…" : s;
  }
  function _quote(s) {
    return '"' + String(s).replace(/\\/g, "\\\\").replace(/"/g, '\\"') + '"';
  }
  function _isHidden(el) {
    if (!_isElement(el)) return false;
    if (el.hidden) return true;
    var hw = _winOf(el);
    var cs = null;
    try { cs = (hw && hw.getComputedStyle) ? hw.getComputedStyle(el) : ((typeof getComputedStyle === "function") ? getComputedStyle(el) : null); } catch (_) { cs = null; }
    if (cs && (cs.display === "none" || cs.visibility === "hidden" || cs.visibility === "collapse")) return true;
    return false;
  }
  function _accessibleName(el, role) {
    if (!el || !el.getAttribute) return "";
    var al = el.getAttribute("aria-label");
    if (al && _collapseWs(al)) return _collapseWs(al);
    var lb = el.getAttribute("aria-labelledby");
    if (lb) {
      var parts = [];
      var ids = String(lb).split(/\s+/);
      var adoc = _docOf(el);
      for (var i = 0; i < ids.length; i++) {
        var n = (adoc && adoc.getElementById) ? adoc.getElementById(ids[i]) : null;
        if (n) parts.push(_collapseWs(n.innerText || n.textContent || ""));
      }
      var joined = _collapseWs(parts.join(" "));
      if (joined) return joined;
    }
    var tag = _tagOf(el);
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
      if (el.labels && el.labels.length) {
        var lt = _collapseWs(el.labels[0].innerText || el.labels[0].textContent || "");
        if (lt) return lt;
      }
      var ph = el.getAttribute("placeholder");
      if (ph && _collapseWs(ph)) return _collapseWs(ph);
      if (tag === "INPUT") {
        var t = String(el.type || "").toLowerCase();
        if (t === "button" || t === "submit" || t === "reset") return _collapseWs(el.value || "");
      }
      var ti = el.getAttribute("title");
      if (ti && _collapseWs(ti)) return _collapseWs(ti);
      return "";
    }
    if (tag === "IMG") return _collapseWs(el.getAttribute("alt") || "");
    return _collapseWs(el.innerText || el.textContent || "");
  }
  function _snapRole(el) {
    var role = _implicitRole(el);
    if (!role && el.isContentEditable) role = "textbox";
    return role;
  }
  function _isRefWorthy(el, role) {
    if (role && INTERACTIVE_ROLES[role]) return true;
    if (el.isContentEditable) return true;
    if (el.getAttribute) {
      if (el.getAttribute("onclick") !== null) return true;
      var ti = el.getAttribute("tabindex");
      if (ti !== null && Number(ti) >= 0) return true;
    }
    return false;
  }
  function _selectedOptionText(sel) {
    var opts = sel.options || [];
    for (var i = 0; i < opts.length; i++) {
      if (opts[i].selected) return _collapseWs(opts[i].textContent || opts[i].label || "");
    }
    return "";
  }
  function _snapAttrs(el, role, tag) {
    var attrs = [];
    if (isDisabled(el)) attrs.push("disabled");
    if (role === "checkbox" || role === "radio" || role === "switch" || role === "menuitemcheckbox" || role === "menuitemradio") {
      if (el.checked || (el.getAttribute && el.getAttribute("aria-checked") === "true")) attrs.push("checked");
    }
    if (el.getAttribute) {
      var ae = el.getAttribute("aria-expanded");
      if (ae === "true") attrs.push("expanded");
      else if (ae === "false") attrs.push("collapsed");
      if (el.getAttribute("readonly") !== null || el.readOnly) attrs.push("readonly");
      if (el.required || el.getAttribute("aria-required") === "true") attrs.push("required");
    }
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
      var tv = el.value;
      if (tv != null && String(tv) !== "" && String(el.type || "").toLowerCase() !== "password") {
        attrs.push("value=" + _quote(_truncate(_collapseWs(tv), 60)));
      }
    }
    if (tag === "SELECT") {
      var opt = _selectedOptionText(el);
      if (opt) attrs.push("selected=" + _quote(_truncate(opt, 60)));
    }
    if (tag === "A" && el.getAttribute && el.getAttribute("href")) {
      attrs.push("href=" + _quote(_truncate(String(el.getAttribute("href")), 80)));
    }
    return attrs;
  }
  function _headingLevelAttrs(el, tag) {
    var m = /^H([1-6])$/.exec(tag);
    if (m) return ["level=" + m[1]];
    if (el.getAttribute && el.getAttribute("aria-level")) return ["level=" + el.getAttribute("aria-level")];
    return [];
  }

  function _snapElemNode(k, forceAbsorb) {
    if (!k || k.nodeType !== 1) return null;
    var tag = _tagOf(k);
    if (_SKIP_TAGS[tag] || _isHidden(k)) return null;
    var role = _snapRole(k);
    var refWorthy = _isRefWorthy(k, role);
    var kind = role || (refWorthy ? "clickable" : "container");
    var named = refWorthy || SEMANTIC_ROLES[kind] || INTERACTIVE_ROLES[kind];
    var name = named ? _accessibleName(k, role) : "";
    var attrs = refWorthy ? _snapAttrs(k, role, tag) : [];
    if (kind === "heading" && k.getAttribute) {
      var lv = /^H([1-6])$/.exec(tag);
      if (lv) attrs.push("level=" + lv[1]);
      else if (k.getAttribute("aria-level")) attrs.push("level=" + k.getAttribute("aria-level"));
    }
    var childAbsorb = !!forceAbsorb || refWorthy || kind === "heading" || kind === "img";
    var children = _snapCollect(k, childAbsorb, !!forceAbsorb);
    return { kind: kind, name: _truncate(name, 120), attrs: attrs, children: children, el: refWorthy ? k : null, _dom: k };
  }
  function _snapCollect(node, absorbText, forceAbsorb) {
    var out = [];
    var kids = composedChildNodes(node);
    for (var i = 0; i < kids.length; i++) {
      var k = kids[i];
      if (!k) continue;
      if (k.nodeType === 1 && _isFrameEl(k)) {
        var fn = _frameNode(k, forceAbsorb);
        if (fn) out.push(fn);
        continue;
      }
      if (k.nodeType === 3) {
        if (absorbText) continue;
        var raw = (k.nodeValue != null ? k.nodeValue : k.textContent);
        var t = _collapseWs(raw);
        if (!t) continue;
        if (/^[\s\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]+$/.test(t)) continue;
        out.push({ kind: "text", name: _truncate(t, 120), attrs: [], children: [], el: null, _dom: node });
        continue;
      }
      var en = _snapElemNode(k, forceAbsorb);
      if (en) out.push(en);
    }
    return out;
  }
  function _inViewport(el) {
    if (!el || typeof el.getBoundingClientRect !== "function") return false;
    var r;
    try { r = el.getBoundingClientRect(); } catch (_) { return false; }
    if (!r) return false;
    var w = _winOf(el) || window;
    var vw = (typeof w.innerWidth === "number" && w.innerWidth) || 0;
    var vh = (typeof w.innerHeight === "number" && w.innerHeight) || 0;
    if (!(r.width > 0 && r.height > 0 && r.bottom > 0 && r.right > 0 && r.top < vh && r.left < vw)) return false;
    var ch = _frameChain(el);
    if (ch.els.length) {
      var tw = (typeof window !== "undefined" && window.innerWidth) || 0;
      var th = (typeof window !== "undefined" && window.innerHeight) || 0;
      var tx = r.left + ch.offX, ty = r.top + ch.offY;
      if (!(tx < tw && ty < th && tx + r.width > 0 && ty + r.height > 0)) return false;
    }
    return true;
  }
  function _snapFilterViewport(nodes) {
    var out = [];
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      var kids = (n.children && n.children.length) ? _snapFilterViewport(n.children) : [];
      var selfVis = n._dom ? _inViewport(n._dom) : false;
      if (selfVis || kids.length > 0) {
        out.push({ kind: n.kind, name: n.name, attrs: n.attrs, children: kids, el: n.el, _dom: n._dom });
      }
    }
    return out;
  }
  function _snapCountNodes(nodes) {
    var total = 0;
    for (var i = 0; i < nodes.length; i++) {
      total += 1;
      if (nodes[i].children && nodes[i].children.length) total += _snapCountNodes(nodes[i].children);
    }
    return total;
  }
  function _snapshotFrameStats(nodes) {
    var s = { sameOrigin: 0, crossOrigin: 0 };
    function walk(arr) {
      for (var i = 0; i < arr.length; i++) {
        var n = arr[i];
        if (n.kind === "iframe") {
          var a = n.attrs || [];
          if (a.indexOf("cross-origin") >= 0) s.crossOrigin += 1;
          else if (a.indexOf("same-origin") >= 0) s.sameOrigin += 1;
        }
        if (n.children && n.children.length) walk(n.children);
      }
    }
    walk(nodes || []);
    return s;
  }
  function _snapResolveScope(scope) {
    if (scope === "page") {
      var body = document.body || document.documentElement;
      if (!body) throw gaError("snapshot: no document root available", "transient");
      return { mode: "page", el: body, label: "page" };
    }
    if (scope === "viewport") {
      var vbody = document.body || document.documentElement;
      if (!vbody) throw gaError("snapshot: no document root available", "transient");
      return { mode: "viewport", el: vbody, label: "viewport" };
    }
    var refId = parseRef(scope);
    if (refId) {
      return { mode: "element", el: _resolveRef(refId), label: "@" + refId };
    }
    var hits = queryAllComposed(scope);
    if (hits.length === 0) throw gaError("scope selector not found: " + scope, "permanent");
    if (hits.length > 1) {
      throw gaError("scope selector matched " + hits.length + " elements; use a more specific selector", "permanent");
    }
    var scEl = hits[0];
    if (_isFrameEl(scEl) && _frameInfo(scEl).kind === "cross") {
      var ssrc = _frameSrc(scEl);
      throw gaError("scope " + scope + " is a cross-origin iframe" + (ssrc ? " (" + ssrc + ")" : "") +
                    ": same-origin access is not possible", "permanent", "cross_origin_iframe");
    }
    return { mode: "element", el: scEl, label: scope };
  }
  function _snapCompress(nodes) {
    var out = [];
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      if (n.kind !== "text" && n.children && n.children.length) n.children = _snapCompress(n.children);
      // rule 2: collapse empty container
      if (n.kind === "container" && !n.name && !(n.attrs && n.attrs.length) && (!n.children || !n.children.length)) continue;
      // rule 3: flatten single-child container
      if (n.kind === "container" && !n.name && !(n.attrs && n.attrs.length) && !n.el &&
          n.children && n.children.length === 1) {
        out.push(n.children[0]);
        continue;
      }
      out.push(n);
    }
    return out;
  }
  function _indentIsEven(text) {
    var lines = String(text).split("\n");
    for (var i = 0; i < lines.length; i++) {
      var m = /^( *)/.exec(lines[i]);
      if (m && (m[1].length % 2) !== 0) return false;
    }
    return true;
  }
  function _stripLocMetadata(text) {
    var out = "";
    var inQuote = false;
    var i = 0;
    var n = text.length;
    while (i < n) {
      var ch = text[i];
      if (ch === '"' && (i === 0 || text[i - 1] !== "\\")) { inQuote = !inQuote; out += ch; i++; continue; }
      if (!inQuote && ch === "[") {
        var close = text.indexOf("]", i);
        if (close > i) {
          var meta = text.slice(i, close + 1);
          out += meta.replace(/,\s*loc\s*=\s*[A-Za-z0-9_:-]+/g, "");
          i = close + 1;
          continue;
        }
      }
      out += ch;
      i++;
    }
    return out;
  }

  function _serializeSnapshot(nodes, opts, state) {
    var lines = [];
    var count = 0;
    var chars = 0;
    var truncated = false;
    function emit(node, depth) {
      if (truncated) return;
      if (count >= opts.maxNodes) { truncated = true; return; }
      var indent = "";
      for (var d = 0; d < depth; d++) indent += "  ";
      var line = indent + "- " + node.kind;
      if (node.name) line += " " + _quote(node.name);
      var suffix = "";
      for (var a = 0; a < (node.attrs || []).length; a++) suffix += " " + node.attrs[a];
      var refSuffix = node.el ? " [ref=e" + state.nextRef + "]" : "";
      var full = line + refSuffix + suffix;
      var add = full.length + (lines.length ? 1 : 0);
      if (chars + add > opts.maxChars) { truncated = true; return; }
      if (node.el) {
        var refId = "e" + state.nextRef;
        state.nextRef += 1;
        _refs.refs[refId] = node.el;
      }
      lines.push(full);
      chars += add;
      count += 1;
      var kids = node.children || [];
      for (var j = 0; j < kids.length; j++) emit(kids[j], depth + 1);
    }
    for (var k = 0; k < nodes.length; k++) emit(nodes[k], 0);
    return { lines: lines, count: count, truncated: truncated };
  }
  function snapshot(opts) {
    opts = opts || {};
    var maxNodes = Number(opts.maxNodes);
    if (!isFinite(maxNodes) || maxNodes < 1) maxNodes = SNAPSHOT_DEFAULT_MAX_NODES;
    if (maxNodes > 1000) maxNodes = 1000;
    var maxChars = Number(opts.maxChars);
    if (!isFinite(maxChars) || maxChars < 200) maxChars = SNAPSHOT_DEFAULT_MAX_CHARS;
    if (maxChars > 50000) maxChars = 50000;
    var includeText = opts.includeText !== false;
    var scopeArg = (opts.scope == null || String(opts.scope).trim() === "") ? "page" : String(opts.scope).trim();
    // Invariant: resolve scope (may use @eN from previous version) BEFORE resetting _refs.
    var scopeInfo = _snapResolveScope(scopeArg);
    _refs.version += 1;
    _refs.refs = Object.create(null);
    var forceAbsorb = !includeText;
    var raw;
    if (scopeInfo.mode === "element") {
      if (_isFrameEl(scopeInfo.el)) {
        var fsn = _frameNode(scopeInfo.el, forceAbsorb);
        if (fsn && fsn.el && fsn.el.__gaCrossOrigin) {
          throw gaError("scope is a cross-origin iframe: same-origin access is not possible", "permanent", "cross_origin_iframe");
        }
        raw = fsn ? [fsn] : [];
      } else {
        var sn = _snapElemNode(scopeInfo.el, forceAbsorb);
        if (sn && (sn.el || sn.kind !== "container")) raw = [sn];
        else raw = _snapCollect(scopeInfo.el, forceAbsorb, forceAbsorb);
      }
    } else {
      raw = _snapCollect(scopeInfo.el, forceAbsorb, forceAbsorb);
      if (scopeInfo.mode === "viewport") raw = _snapFilterViewport(raw);
    }
    var tree = _snapCompress(raw);
    var totalNodes = _snapCountNodes(tree);
    var state = { nextRef: 1 };
    var res = _serializeSnapshot(tree, { maxNodes: maxNodes, maxChars: maxChars }, state);
    var text = res.lines.join("\n");
    if (_indentIsEven(text)) text = _stripLocMetadata(text);
    var omittedNodes = totalNodes - res.count;
    var isTruncated = !!(res.truncated || omittedNodes > 0);
    if (isTruncated) text += (text ? "\n" : "") + "... [truncated]";
    var out = {
      ok: true,
      version: _refs.version,
      scope: scopeInfo.label,
      includeText: includeText,
      url: (typeof location !== "undefined" && location.href) ? String(location.href) : "",
      title: (typeof document !== "undefined" && document.title) ? String(document.title) : "",
      snapshot: text,
      refs: state.nextRef - 1,
      nodes: res.count,
      truncated: isTruncated,
      chars: text.length,
      totalNodes: totalNodes,
      omittedNodes: omittedNodes
    };
    if (isTruncated) {
      out.hint = "snapshot truncated: showing " + res.count + "/" + totalNodes +
        " nodes, " + text.length + "/" + maxChars +
        " chars. Zoom in with scope=\"<css|@eN>\", raise maxChars (<=50000)/maxNodes (<=1000), or set includeText:false.";
    }
    var frameStats = _snapshotFrameStats(tree);
    if (frameStats.sameOrigin || frameStats.crossOrigin) out.frames = frameStats;
    return out;
  }

  function sleep(ms) {
    var n = Number(ms);
    if (!isFinite(n) || n < 0) n = 0;
    if (n > 30000) n = 30000;
    return new Promise(function (resolve) { setTimeout(resolve, n); });
  }

  function cdp(calls, timeoutMs) {
    return new Promise(function (resolve, reject) {
      if (!Array.isArray(calls) || calls.length < 1 || calls.length > 16) {
        reject(gaError("cdp: calls must be an array with 1..16 entries", "permanent"));
        return;
      }
      for (var i = 0; i < calls.length; i++) {
        if (!calls[i] || !CDP_WHITELIST[calls[i].method]) {
          reject(gaError("cdp: method not allowed: " + (calls[i] && calls[i].method), "permanent"));
          return;
        }
      }
      var id = "ga_" + Date.now() + "_" + Math.random().toString(36).slice(2);
      var timer = null;
      var done = false;
      function finish() {
        if (done) return;
        done = true;
        if (timer) clearTimeout(timer);
        window.removeEventListener("message", onMsg);
      }
      function onMsg(ev) {
        if (ev.source !== window) return;
        var d = ev.data;
        if (!d || d.__gaCdpResp !== id) return;
        finish();
        if (d.ok) resolve(d.results || []);
        else reject(gaError("受信桥不可用，请重载扩展（" + (d.error || "CDP relay failed") + "）", "transient"));
      }
      var ms = Number(timeoutMs);
      if (!isFinite(ms) || ms <= 0) ms = 10000;
      timer = setTimeout(function () {
        finish();
        reject(gaError("受信桥不可用或超时，请重载扩展（trusted CDP relay unavailable）", "transient"));
      }, ms);
      window.addEventListener("message", onMsg);
      window.postMessage({ __gaCdpReq: id, calls: calls }, "*");
    });
  }

  async function cdpCall(method, params) {
    var r = await cdp([{ method: method, params: params || {} }]);
    return r[0];
  }

  function queryUnique(sel) {
    if (typeof sel !== "string" || !sel.trim()) {
      throw gaError("selector must be a non-empty string", "permanent");
    }
    var refId = parseRef(sel);
    if (refId) return _resolveRef(refId);
    var list = queryAllComposed(sel.trim());
    if (list.length !== 1) {
      var extra = "";
      if (list.length > 1) {
        for (var qi = 0; qi < list.length; qi++) {
          if (_docOf(list[qi]) !== document) { extra = " (matches span the main document and same-origin iframe(s))"; break; }
        }
      } else {
        var nCross = 0;
        try { nCross = _countCrossOriginFrames(); } catch (_) { nCross = 0; }
        if (nCross > 0) extra = " (note: " + nCross + " cross-origin iframe(s) are not searchable; see __ga.snapshot() markers)";
      }
      throw gaError("selector must match exactly 1 element, matched " + list.length + ": " + sel + extra,
                    list.length > 1 ? "permanent" : "transient");
    }
    return list[0];
  }

  function isDisabled(el) {
    if (!_isElement(el)) return false;
    return _hasNativeDisabled(el) || _isAriaDisabled(el);
  }

  function isEditable(el) {
    if (isDisabled(el) || el.readOnly) return false;
    if (el.isContentEditable) return true;
    var tag = (el.tagName || "").toUpperCase();
    if (tag === "TEXTAREA") return true;
    if (tag === "INPUT") {
      var t = (el.type || "text").toLowerCase();
      return ["text", "search", "email", "url", "tel", "password", "number", "date",
              "datetime-local", "month", "week", "time"].indexOf(t) >= 0;
    }
    return false;
  }

  function _isEditableKind(el) {
    if (!el) return false;
    if (el.isContentEditable) return true;
    var tag = (el.tagName || "").toUpperCase();
    if (tag === "TEXTAREA") return true;
    if (tag === "INPUT") {
      var t = (el.type || "text").toLowerCase();
      return ["text", "search", "email", "url", "tel", "password", "number", "date",
              "datetime-local", "month", "week", "time"].indexOf(t) >= 0;
    }
    return false;
  }

  function _labelOf(el, opts) {
    if (opts && opts.selector != null) return String(opts.selector);
    if (el && el.id) return "#" + el.id;
    var t = _tagOf(el).toLowerCase();
    return t || "element";
  }

  /* Shared point preparation for pointer actions (click/hover/check/uncheck/type).
     opts: { force?, selector?, position?: {x?, y?} }  (position = fractional 0..1 of the clipped rect)
     - force skips isDisabled + obscuration hit-test, but NOT connectedness / rect checks.
     - returns {x, y, width, height} (rounded) */
  function _preparePoint(el, opts) {
    opts = opts || {};
    var force = opts.force === true;
    var label = _labelOf(el, opts);
    if (!el || typeof el.getBoundingClientRect !== "function") {
      throw gaError("element not found", "transient");
    }
    if (!el.isConnected) {
      throw gaError("element is not connected to the document: " + label, "transient");
    }
    if (!force && isDisabled(el)) {
      throw gaError("element is disabled: " + label, "transient");
    }
    try { el.scrollIntoView({ block: "center", inline: "center", behavior: "auto" }); } catch (_) {}
    if (!force) {
      var w0 = _winOf(el) || window;
      var cs = null;
      try { cs = w0.getComputedStyle ? w0.getComputedStyle(el) : null; } catch (_) { cs = null; }
      if (cs && (cs.visibility === "hidden" || cs.display === "none")) {
        throw gaError("element has zero size or is not visible", "transient");
      }
    }
    var rects = [];
    if (typeof el.getClientRects === "function") {
      var raw = el.getClientRects() || [];
      for (var i = 0; i < raw.length; i++) {
        var q = raw[i];
        if (q && q.width > 0 && q.height > 0) rects.push(q);
      }
    }
    if (!rects.length) {
      var b = el.getBoundingClientRect();
      if (b && b.width > 0 && b.height > 0) rects.push(b);
    }
    if (!rects.length) {
      if (force) throw gaError("element has no rect (zero size / detached): " + label, "permanent", "no_rect");
      throw gaError("element has zero size or is not visible", "transient");
    }
    var chain = _frameChain(el);
    var win0 = _winOf(el) || window;
    var best = null;
    var bestInfo = null;
    for (var j = 0; j < rects.length; j++) {
      var info = _clipToViewport(rects[j], win0);
      if (info.area > 0 && (!bestInfo || info.area > bestInfo.area)) { best = rects[j]; bestInfo = info; }
    }
    if (!best) {
      if (force) throw gaError("element has no rect inside the viewport: " + label, "permanent", "no_rect");
      throw gaError("element center is outside the viewport", "transient");
    }
    var px = 0.5, py = 0.5;
    if (opts.position && typeof opts.position === "object") {
      var vx = Number(opts.position.x); if (isFinite(vx)) px = Math.min(1, Math.max(0, vx));
      var vy = Number(opts.position.y); if (isFinite(vy)) py = Math.min(1, Math.max(0, vy));
    }
    var x = bestInfo.left + bestInfo.width * px;
    var y = bestInfo.top + bestInfo.height * py;
    var topX = x + chain.offX;
    var topY = y + chain.offY;
    if (chain.els.length) {
      var topProbe = _clipToViewport({ left: topX - 0.5, top: topY - 0.5, width: 1, height: 1, right: topX + 0.5, bottom: topY + 0.5 }, window);
      if (!(topProbe.area > 0)) {
        if (force) throw gaError("element has no rect inside the viewport: " + label, "permanent", "no_rect");
        throw gaError("element center is outside the viewport", "transient");
      }
    }
    if (!force) {
      var hit = hitElementAtPoint(topX, topY);
      if (!_isHitAllowed(el, hit)) {
        throw gaError("element is obscured at center (" + Math.round(topX) + "," + Math.round(topY) + ") by " +
                      describeHitTarget(hit) + " intercepts pointer events", "transient");
      }
    }
    return { x: Math.round(topX), y: Math.round(topY), width: Math.round(best.width), height: Math.round(best.height) };
  }

  function rectOf(el) {
    return _preparePoint(el, {});
  }

  function _mouseCalls(pos, clickCount) {
    return [
      { method: "Emulation.setFocusEmulationEnabled", params: { enabled: true } },
      { method: "Input.dispatchMouseEvent", params: { type: "mouseMoved", x: pos.x, y: pos.y, button: "none", buttons: 0 } },
      { method: "Input.dispatchMouseEvent", params: { type: "mousePressed", x: pos.x, y: pos.y, button: "left", buttons: 1, clickCount: clickCount || 1 } },
      { method: "Input.dispatchMouseEvent", params: { type: "mouseReleased", x: pos.x, y: pos.y, button: "left", buttons: 0, clickCount: clickCount || 1 } }
    ];
  }

  function _clampNum(v, fallback, minV, maxV) {
    var n = (v == null || v === "") ? NaN : Number(v);
    if (!isFinite(n)) n = fallback;
    if (n < minV) n = minV;
    if (n > maxV) n = maxV;
    return n;
  }

  async function _actionGate(prepare, opts) {
    opts = opts || {};
    var timeoutMs = _clampNum(opts.timeoutMs, ACTION_WAIT_DEFAULT_MS, 0, ACTION_WAIT_MAX_MS);
    var intervalMs = _clampNum(opts.intervalMs, ACTION_POLL_DEFAULT_MS, 20, 1000);
    var t0 = Date.now();
    var attempts = 0;
    while (true) {
      attempts += 1;
      try {
        var val = await prepare();
        return { value: val, attempts: attempts, waitedMs: Date.now() - t0 };
      } catch (e) {
        var retryable = e && e.kind === "transient" && e.code !== "ref_unknown";
        var elapsed = Date.now() - t0;
        var remain = timeoutMs - elapsed;
        if (!retryable || remain <= 0) {
          if (attempts > 1 || (retryable && remain <= 0)) {
            e.message += " (auto-wait: " + attempts + " attempt(s) in " + elapsed + "ms)";
          }
          throw e;
        }
        await sleep(Math.min(intervalMs, remain));
      }
    }
  }

  async function click(selector, opts) {
    opts = opts || {};
    var force = opts.force === true;
    var prep = await _actionGate(function () {
      var el = queryUnique(selector);
      var pos = _preparePoint(el, { force: force, selector: selector, position: opts.position });
      return { el: el, pos: pos };
    }, opts);
    var el = prep.value.el;
    var pos = prep.value.pos;
    var trusted = opts.trusted !== false;
    if (!trusted) {
      try { el.focus(); } catch (_) {}
      el.click();
      return _attachDialogs({ ok: true, trusted: false, selector: selector, x: pos.x, y: pos.y,
               attempts: prep.attempts, waitedMs: prep.waitedMs });
    }
    await cdp(_mouseCalls(pos, opts.clickCount || 1));
    return _attachDialogs({ ok: true, trusted: true, selector: selector, x: pos.x, y: pos.y,
             attempts: prep.attempts, waitedMs: prep.waitedMs });
  }

  async function type(selector, text, opts) {
    opts = opts || {};
    if (typeof text !== "string") throw gaError("text must be a string", "permanent");
    if (text.length > 10000) throw gaError("text too long (>10000 chars)", "permanent");
    var force = opts.force === true;
    var prep = await _actionGate(function () {
      var el = queryUnique(selector);
      if (force) {
        if (!_isEditableKind(el) || el.readOnly) throw gaError("element is not editable or is disabled/readonly: " + selector, "transient");
      } else if (!isEditable(el)) {
        throw gaError("element is not editable or is disabled/readonly: " + selector, "transient");
      }
      var pos = _preparePoint(el, { force: force, selector: selector, position: opts.position });
      return { el: el, pos: pos };
    }, opts);
    var el = prep.value.el;
    var pos = prep.value.pos;
    var trusted = opts.trusted !== false;
    if (!trusted) {
      try { el.focus(); } catch (_) {}
      if (el.isContentEditable) {
        el.textContent = text;
      } else {
        var ew = _winOf(el) || window;
        var TA = ew.HTMLTextAreaElement || (typeof HTMLTextAreaElement !== "undefined" ? HTMLTextAreaElement : null);
        var IN = ew.HTMLInputElement || (typeof HTMLInputElement !== "undefined" ? HTMLInputElement : null);
        var proto = el.tagName === "TEXTAREA" ? (TA && TA.prototype) : (IN && IN.prototype);
        var desc = proto ? Object.getOwnPropertyDescriptor(proto, "value") : null;
        if (desc && desc.set) desc.set.call(el, text); else el.value = text;
      }
      var Ev = (_winOf(el) && _winOf(el).Event) || Event;
      el.dispatchEvent(new Ev("input", { bubbles: true }));
      el.dispatchEvent(new Ev("change", { bubbles: true }));
      return _attachDialogs({ ok: true, trusted: false, selector: selector, x: pos.x, y: pos.y, textLength: text.length,
               attempts: prep.attempts, waitedMs: prep.waitedMs });
    }
    var calls = _mouseCalls(pos, 1);
    calls.push({ method: "Input.insertText", params: { text: text } });
    await cdp(calls);
    return _attachDialogs({ ok: true, trusted: true, selector: selector, x: pos.x, y: pos.y, textLength: text.length,
             attempts: prep.attempts, waitedMs: prep.waitedMs });
  }

  /* ===== press: single keys + modifier combos ("Control+Shift+Tab") ===== */
  var _MOD_ORDER = ["Control", "Alt", "Shift", "Meta"];
  var _MOD_BITS = { Alt: 1, Control: 2, Meta: 4, Shift: 8 };
  var _MOD_KEYS = { Control: 1, Shift: 1, Alt: 1, Meta: 1 };
  var _KEY_ALIASES = {
    ctrl: "Control", control: "Control",
    shift: "Shift", alt: "Alt", option: "Alt",
    meta: "Meta", cmd: "Meta", command: "Meta",
    return: "Enter", enter: "Enter",
    esc: "Escape", escape: "Escape",
    space: "Space", spacebar: "Space",
    plus: "Plus",
    tab: "Tab", backspace: "Backspace", delete: "Delete", insert: "Insert",
    home: "Home", end: "End", pageup: "PageUp", pagedown: "PageDown",
    up: "ArrowUp", down: "ArrowDown", left: "ArrowLeft", right: "ArrowRight"
  };

  function _lookupKey(token) {
    if (typeof token !== "string") return null;
    var t = token.trim();
    if (!t) return null;
    var low = t.toLowerCase();
    if (Object.prototype.hasOwnProperty.call(_KEY_ALIASES, low)) return _KEY_ALIASES[low];
    for (var k in KEY_DEFS) {
      if (Object.prototype.hasOwnProperty.call(KEY_DEFS, k) && k.toLowerCase() === low) return k;
    }
    if (/^[a-zA-Z0-9]$/.test(t)) return low;
    return null;
  }

  function _keyDefFor(name) {
    if (Object.prototype.hasOwnProperty.call(KEY_DEFS, name)) return KEY_DEFS[name];
    if (/^[a-z]$/.test(name)) {
      var up = name.toUpperCase();
      return [name, "Key" + up, up.charCodeAt(0), name, up];
    }
    if (/^[0-9]$/.test(name)) {
      return [name, "Digit" + name, name.charCodeAt(0), name, null];
    }
    return null;
  }

  function _parseCombo(spec) {
    if (typeof spec !== "string" || !spec.trim()) {
      throw gaError("key must be a non-empty string like \"Enter\" or \"Control+Shift+Tab\"", "permanent", "bad_combo");
    }
    var parts = spec.trim().split("+");
    var names = [];
    for (var i = 0; i < parts.length; i++) {
      var seg = parts[i].trim();
      if (!seg) throw gaError("bad key combo (empty segment): " + spec, "permanent", "bad_combo");
      var n = _lookupKey(seg);
      if (!n) {
        throw gaError("key not allowed: " + seg + " (allowed: Enter, Tab, Escape, Backspace, Delete, Insert, " +
          "ArrowUp/Down/Left/Right, Home, End, PageUp, PageDown, Space, F1-F12, a-z, 0-9, modifiers " +
          "Control/Alt/Shift/Meta, and Plus Minus Comma Period Slash Semicolon Quote Backtick BracketLeft BracketRight Backslash)",
          "permanent", "key_not_allowed");
      }
      names.push(n);
    }
    var mods = [];
    for (var j = 0; j < names.length - 1; j++) {
      var nm = names[j];
      if (!_MOD_KEYS[nm]) {
        throw gaError("bad key combo (non-modifier \"" + nm + "\" must be the last segment): " + spec, "permanent", "bad_combo");
      }
      if (mods.indexOf(nm) >= 0) {
        throw gaError("bad key combo (duplicate modifier " + nm + "): " + spec, "permanent", "bad_combo");
      }
      mods.push(nm);
    }
    var baseName = names[names.length - 1];
    if (names.length > 1 && _MOD_KEYS[baseName]) {
      throw gaError("bad key combo (modifier cannot be the final key): " + spec, "permanent", "bad_combo");
    }
    var def = _keyDefFor(baseName);
    if (!def) throw gaError("key not allowed: " + baseName, "permanent", "key_not_allowed");
    var mask = 0;
    var ordered = [];
    for (var m = 0; m < _MOD_ORDER.length; m++) {
      if (mods.indexOf(_MOD_ORDER[m]) >= 0) { ordered.push(_MOD_ORDER[m]); mask |= _MOD_BITS[_MOD_ORDER[m]]; }
    }
    return { mods: ordered, mask: mask, baseName: baseName, def: def };
  }

  async function press(key, opts) {
    opts = opts || {};
    var combo = _parseCombo(key);
    var def = combo.def;
    var mask = combo.mask;
    var shiftOnly = (mask === 8);
    var hasOtherMod = (mask & 7) !== 0;
    var keyName = def[0];
    if (shiftOnly && /^[a-z]$/.test(keyName)) keyName = keyName.toUpperCase();
    var text = null;
    if (!hasOtherMod) text = shiftOnly ? (def[4] !== undefined ? def[4] : null) : (def[3] !== undefined ? def[3] : null);
    var base = {
      key: keyName,
      code: def[1],
      windowsVirtualKeyCode: def[2],
      nativeVirtualKeyCode: def[2]
    };
    if (mask) base.modifiers = mask;
    var kd = { type: "keyDown", key: keyName, code: def[1],
               windowsVirtualKeyCode: def[2], nativeVirtualKeyCode: def[2] };
    if (mask) kd.modifiers = mask;
    if (text !== null) { kd.text = text; kd.unmodifiedText = text; }
    var calls = [
      { method: "Emulation.setFocusEmulationEnabled", params: { enabled: true } },
      { method: "Input.dispatchKeyEvent", params: Object.assign({ type: "rawKeyDown" }, base) }
    ];
    if (text !== null) calls.push({ method: "Input.dispatchKeyEvent", params: kd });
    calls.push({ method: "Input.dispatchKeyEvent", params: Object.assign({ type: "keyUp" }, base) });
    await cdp(calls);
    var normalized = combo.mods.concat([combo.baseName]).join("+");
    return { ok: true, key: normalized, modifiers: mask, steps: calls.length };
  }

  function read(selector, opts) {
    opts = opts || {};
    var el = queryUnique(selector);
    var maxLen = Number(opts.max);
    if (!isFinite(maxLen) || maxLen < 1) maxLen = 2000;
    if (maxLen > 10000) maxLen = 10000;
    var full = el.textContent || "";
    full = full.trim();
    var truncated = full.length > maxLen;
    var text = truncated ? full.slice(0, maxLen) : full;
    return { ok: true, selector: selector, text: text, truncated: truncated, length: full.length };
  }

  function _pageTextIn(doc, depth, seen) {
    if (!doc || depth > 8 || seen.indexOf(doc) >= 0) return "";
    seen.push(doc);
    var body = doc.body || doc.documentElement;
    var t = body ? (body.innerText || body.textContent || "") : "";
    var frames = [];
    try { frames = doc.querySelectorAll ? (doc.querySelectorAll("iframe, frame") || []) : []; } catch (_) { frames = []; }
    for (var i = 0; i < frames.length; i++) {
      var fe = frames[i];
      if (!fe || !_isFrameEl(fe)) continue;
      var fi = _frameInfo(fe);
      if (fi.kind === "same") {
        var sub = _pageTextIn(fi.doc, depth + 1, seen);
        if (sub) t += (t ? "\n" : "") + sub;
      }
    }
    return t;
  }
  function _pageText() {
    return _pageTextIn(document, 0, []);
  }

  function verify(condition) {
    if (!condition || typeof condition !== "object") {
      throw gaError("condition must be an object {type, value}", "permanent");
    }
    var type = condition.type;
    var value = condition.value;
    if (type === "text_contains") return _pageText().indexOf(String(value)) >= 0;
    if (type === "text_not_contains") return _pageText().indexOf(String(value)) < 0;
    if (type === "url_contains") return location.href.indexOf(String(value)) >= 0;
    if (type === "element_exists" || type === "element_missing") {
      var v = String(value);
      var rid = parseRef(v);
      var found = false;
      if (rid) {
        try { _resolveRef(rid); found = true; } catch (e) { found = false; }
      } else {
        found = queryAllComposed(v).length > 0;
      }
      return type === "element_exists" ? found : !found;
    }
    throw gaError("unsupported condition type: " + type +
      " (use text_contains/text_not_contains/element_exists/element_missing/url_contains)", "permanent");
  }

  async function wait(condition, timeoutMs, intervalMs) {
    var timeout = Number(timeoutMs);
    if (!isFinite(timeout) || timeout < 1) timeout = 5000;
    if (timeout > 30000) timeout = 30000;
    var interval = Number(intervalMs);
    if (!isFinite(interval) || interval < 20) interval = 100;
    var start = Date.now();
    while (true) {
      var ok = false;
      try { ok = verify(condition); } catch (e) { throw e; }
      if (ok) return { ok: true, elapsed_ms: Date.now() - start, condition: condition.type };
      if (Date.now() - start >= timeout) {
        throw gaError("wait timeout after " + timeout + "ms: " + JSON.stringify(condition), "transient");
      }
      await sleep(interval);
    }
  }

  async function shot(opts) {
    opts = opts || {};
    var params = { format: "png", fromSurface: true, captureBeyondViewport: false };
    var res = await cdpCall("Page.captureScreenshot", params);
    if (!res || !res.data) throw gaError("Page.captureScreenshot returned no data", "transient");
    return { ok: true, mime: "image/png", dataUrl: "data:image/png;base64," + res.data };
  }

  /* ===== native dialogs shim reader (window.__gaDialogs, MAIN world, disable_dialogs.js) ===== */
  function _dialogApi() {
    var w = (typeof window !== "undefined") ? window : null;
    var api = w && w.__gaDialogs;
    if (api && typeof api.report === "function") return api;
    return null;
  }

  function _dialogCursor() {
    var s = _refs;
    if (!s.dialogs || typeof s.dialogs !== "object") s.dialogs = { seq: 0 };
    var q = Number(s.dialogs.seq);
    if (!isFinite(q) || q < 0) q = 0;
    s.dialogs.seq = q;
    return s.dialogs;
  }

  function _sanitizeDialogEntry(e) {
    var o = {};
    var seqN = Number(e.seq); o.seq = isFinite(seqN) ? seqN : 0;
    if (e.type != null) o.type = String(e.type);
    if (e.message != null) o.message = String(e.message).slice(0, 500);
    if (e.default_value !== undefined) o.default_value = (e.default_value == null) ? null : String(e.default_value).slice(0, 200);
    if (e.action != null) o.action = String(e.action);
    if (e.return_value !== undefined) o.return_value = e.return_value;
    if (e.ts != null) o.ts = Number(e.ts) || 0;
    if (e.url != null) o.url = String(e.url);
    if (e.title != null) o.title = String(e.title).slice(0, 200);
    return o;
  }

  function _dialogPoll(api, since, all) {
    var poll = null;
    try { poll = api.report({ op: "poll", since: since }); } catch (_) { poll = null; }
    if (!poll || typeof poll !== "object") {
      throw gaError("__gaDialogs.report('poll') returned an invalid result", "transient");
    }
    var raw = Array.isArray(poll.entries) ? poll.entries : [];
    var events = [];
    var maxSeq = 0;
    for (var i = 0; i < raw.length; i++) {
      var e = raw[i];
      if (!e || typeof e !== "object") continue;
      var se = _sanitizeDialogEntry(e);
      if (se.seq > maxSeq) maxSeq = se.seq;
      if (!all && se.seq <= since) continue;
      events.push(se);
    }
    if (events.length > 50) events = events.slice(events.length - 50);
    var reported = Number(poll.seq);
    if (!isFinite(reported) || reported < 0) reported = 0;
    return { events: events, maxSeq: maxSeq, reported: reported, policy: poll.policy !== undefined ? poll.policy : null };
  }

  function _dialogDrain() {
    try {
      var api = _dialogApi();
      if (!api) return [];
      var cur = _dialogCursor();
      var r = _dialogPoll(api, cur.seq, false);
      var top = Math.max(cur.seq, r.maxSeq, r.reported);
      cur.seq = top;
      return r.events;
    } catch (_) { return []; }
  }

  function _attachDialogs(result) {
    try {
      var evs = _dialogDrain();
      if (evs && evs.length) result.dialogs = evs;
    } catch (_) {}
    return result;
  }

  function _validateDialogPolicy(p) {
    if (p === undefined || p === null) return null;
    if (typeof p !== "object" || Array.isArray(p)) {
      throw gaError("dialog policy must be an object like {alert:'accept', confirm:'dismiss', prompt:{action:'accept', text:'hi'}}", "permanent", "bad_policy");
    }
    var out = {};
    if (p.alert !== undefined) {
      if (p.alert !== "accept" && p.alert !== "dismiss") throw gaError("invalid dialog policy alert: " + String(p.alert) + " (use 'accept'|'dismiss')", "permanent", "bad_policy");
      out.alert = p.alert;
    }
    if (p.confirm !== undefined) {
      if (p.confirm !== "accept" && p.confirm !== "dismiss") throw gaError("invalid dialog policy confirm: " + String(p.confirm) + " (use 'accept'|'dismiss')", "permanent", "bad_policy");
      out.confirm = p.confirm;
    }
    if (p.prompt !== undefined) {
      var pr = p.prompt;
      if (!pr || typeof pr !== "object" || Array.isArray(pr)) {
        throw gaError("invalid dialog policy prompt: expected {action?:'accept'|'dismiss', text?:string|null}", "permanent", "bad_policy");
      }
      var po = {};
      if (pr.action !== undefined) {
        if (pr.action !== "accept" && pr.action !== "dismiss") throw gaError("invalid dialog policy prompt.action: " + String(pr.action) + " (use 'accept'|'dismiss')", "permanent", "bad_policy");
        po.action = pr.action;
      }
      if (pr.text !== undefined) {
        if (pr.text !== null && typeof pr.text !== "string") throw gaError("invalid dialog policy prompt.text: must be a string or null", "permanent", "bad_policy");
        po.text = pr.text;
      }
      out.prompt = po;
    }
    return out;
  }

  function dialogs(opts) {
    opts = opts || {};
    if (typeof opts !== "object" || Array.isArray(opts)) {
      throw gaError("dialogs opts must be an object {policy?, since?, all?, clear?}", "permanent", "bad_args");
    }
    var newPolicy = _validateDialogPolicy(opts.policy);
    var api = _dialogApi();
    if (!api) {
      return { ok: true, installed: false, policy: null, seq: 0, events: [],
               hint: "disable_dialogs.js shim 未安装；原生弹窗会阻塞页面。请检查扩展是否加载。" };
    }
    var cur = _dialogCursor();
    var policy = null;
    if (newPolicy && Object.keys(newPolicy).length) {
      var pr = null;
      try { pr = api.report({ op: "policy", policy: newPolicy }); } catch (e) {
        throw gaError("dialog policy rejected: " + String((e && e.message) || e), "permanent", "bad_policy");
      }
      if (!pr || pr.ok === false) {
        throw gaError("dialog policy rejected: " + String((pr && pr.error) || "invalid policy"), "permanent", "bad_policy");
      }
      policy = pr.policy !== undefined ? pr.policy : newPolicy;
    }
    var all = opts.all === true;
    var since;
    if (all) since = 0;
    else if (typeof opts.since === "number" && isFinite(opts.since) && opts.since >= 0) since = opts.since;
    else since = cur.seq;
    var r = _dialogPoll(api, since, all);
    cur.seq = Math.max(cur.seq, r.maxSeq, r.reported);
    if (policy === null) policy = r.policy;
    if (opts.clear === true) {
      try { api.report({ op: "clear" }); } catch (_) {}
    }
    return { ok: true, installed: true, policy: policy, seq: Math.max(r.reported, r.maxSeq), events: r.events };
  }

  /* ===== hover ===== */
  async function hover(selector, opts) {
    opts = opts || {};
    var force = opts.force === true;
    var prep = await _actionGate(function () {
      var el = queryUnique(selector);
      var pos = _preparePoint(el, { force: force, selector: selector, position: opts.position });
      return { el: el, pos: pos };
    }, opts);
    var pos = prep.value.pos;
    await cdp([
      { method: "Emulation.setFocusEmulationEnabled", params: { enabled: true } },
      { method: "Input.dispatchMouseEvent", params: { type: "mouseMoved", x: pos.x, y: pos.y, button: "none", buttons: 0 } }
    ]);
    return _attachDialogs({ ok: true, selector: selector, x: pos.x, y: pos.y });
  }

  /* ===== scrollIntoView ===== */
  var _SCROLL_BLOCKS = { start: 1, center: 1, end: 1, nearest: 1 };
  var _SCROLL_INLINES = { start: 1, center: 1, end: 1, nearest: 1 };

  async function scrollIntoView(selector, opts) {
    opts = opts || {};
    var block = (opts.block === undefined || opts.block === null) ? "center" : String(opts.block);
    var inline = (opts.inline === undefined || opts.inline === null) ? "nearest" : String(opts.inline);
    if (!_SCROLL_BLOCKS[block]) throw gaError("bad scroll block: " + block + " (use start|center|end|nearest)", "permanent", "bad_args");
    if (!_SCROLL_INLINES[inline]) throw gaError("bad scroll inline: " + inline + " (use start|center|end|nearest)", "permanent", "bad_args");
    var prep = await _actionGate(function () {
      var el = queryUnique(selector);
      if (!el || typeof el.getBoundingClientRect !== "function") throw gaError("element not found", "transient");
      if (!el.isConnected) throw gaError("element is not connected to the document: " + selector, "transient");
      return el;
    }, opts);
    var el = prep.value;
    var chain = _frameChain(el);
    var win0 = _winOf(el) || window;
    var before = el.getBoundingClientRect();
    var sb = null;
    try { sb = el.scrollIntoView({ block: block, inline: inline, behavior: "instant" }); } catch (_) {
      try { el.scrollIntoView({ block: block, inline: inline, behavior: "auto" }); } catch (__) {}
    }
    if (sb && typeof sb.then === "function") { try { await sb; } catch (_) {} }
    var after = el.getBoundingClientRect();
    var vw = (typeof win0 !== "undefined" && win0.innerWidth) ? win0.innerWidth : 0;
    var vh = (typeof win0 !== "undefined" && win0.innerHeight) ? win0.innerHeight : 0;
    var inViewport = !!(after && after.width > 0 && after.height > 0 &&
      after.left < vw && after.right > 0 && after.top < vh && after.bottom > 0);
    if (inViewport && chain.els.length) {
      var tw = (typeof window !== "undefined" && window.innerWidth) ? window.innerWidth : 0;
      var th = (typeof window !== "undefined" && window.innerHeight) ? window.innerHeight : 0;
      var tx = after.left + chain.offX, ty = after.top + chain.offY;
      inViewport = !!(tx < tw && ty < th && tx + after.width > 0 && ty + after.height > 0);
    }
    var scrolled = false;
    if (before && after) {
      scrolled = Math.abs(after.left - before.left) > 1 || Math.abs(after.top - before.top) > 1;
    }
    var topW = (typeof window !== "undefined" && window.innerWidth) ? window.innerWidth : 0;
    var topH = (typeof window !== "undefined" && window.innerHeight) ? window.innerHeight : 0;
    return {
      ok: true,
      selector: selector,
      scrolled: scrolled,
      in_viewport: inViewport,
      rect: { x: Math.round(after.left + chain.offX), y: Math.round(after.top + chain.offY), width: Math.round(after.width), height: Math.round(after.height) },
      viewport: { width: Math.round(topW), height: Math.round(topH) },
      attempts: prep.attempts,
      waitedMs: prep.waitedMs
    };
  }

  /* ===== check / uncheck ===== */
  var _CHECK_ROLES = { checkbox: 1, switch: 1, menuitemcheckbox: 1, radio: 1 };

  function _checkableKind(el) {
    var tag = _tagOf(el);
    if (tag === "INPUT") {
      var t = String(el.type || "").toLowerCase();
      if (t === "checkbox") return { state: "input", radio: false };
      if (t === "radio") return { state: "input", radio: true };
      return null;
    }
    var role = "";
    try { role = String(el.getAttribute ? (el.getAttribute("role") || "") : "").trim().toLowerCase(); } catch (_) { role = ""; }
    if (role && _CHECK_ROLES[role]) return { state: "aria", radio: role === "radio" };
    return null;
  }

  function _isCheckedState(el, kind) {
    if (kind.state === "input") return el.checked === true;
    try { return String(el.getAttribute("aria-checked") || "").toLowerCase() === "true"; } catch (_) { return false; }
  }

  function _nextFrame() {
    return new Promise(function (resolve) {
      var done = false;
      function fin() { if (!done) { done = true; resolve(); } }
      if (typeof requestAnimationFrame === "function") {
        try { requestAnimationFrame(fin); } catch (_) {}
        setTimeout(fin, 50);
      } else {
        setTimeout(fin, 0);
      }
    });
  }

  async function _checkAction(selector, opts, target) {
    opts = opts || {};
    var force = opts.force === true;
    var trusted = opts.trusted !== false;
    var prep = await _actionGate(function () {
      var el = queryUnique(selector);
      var kind = _checkableKind(el);
      if (!kind) throw gaError("element is not checkable (expected input[type=checkbox|radio] or role checkbox/switch/menuitemcheckbox/radio): " + selector, "permanent", "not_checkable");
      if (!el.isConnected) throw gaError("element is not connected to the document: " + selector, "transient");
      if (!target && kind.radio) throw gaError("cannot uncheck a radio (select another radio in the group instead): " + selector, "permanent", "cannot_uncheck_radio");
      var before = _isCheckedState(el, kind);
      if (before === target) return { el: el, kind: kind, before: before, pos: null };
      var pos = _preparePoint(el, { force: force, selector: selector });
      return { el: el, kind: kind, before: before, pos: pos };
    }, opts);
    var v = prep.value;
    var el = v.el;
    if (v.pos === null) {
      return _attachDialogs({ ok: true, selector: selector, checked: v.before, changed: false, state: v.kind.state });
    }
    if (!trusted) {
      try { el.focus(); } catch (_) {}
      el.click();
    } else {
      await cdp(_mouseCalls(v.pos, 1));
    }
    await sleep(0);
    await _nextFrame();
    var after = _isCheckedState(el, v.kind);
    if (after !== target) {
      throw gaError("check failed: " + selector + " expected checked=" + target + " but read back checked=" + after +
                    " (before=" + v.before + "); if this is a custom widget that does not toggle on click, use snapshot + click",
                    "permanent", "check_failed");
    }
    return _attachDialogs({ ok: true, selector: selector, checked: after, changed: true, state: v.kind.state });
  }

  async function check(selector, opts) {
    return _checkAction(selector, opts, true);
  }

  async function uncheck(selector, opts) {
    return _checkAction(selector, opts, false);
  }

  /* ===== selectOption (native <select> only) ===== */
  function _normLabel(s) {
    return String(s == null ? "" : s).replace(/\s+/g, " ").trim();
  }

  function _optionLabel(o) {
    var raw = (o && o.label != null && String(o.label) !== "") ? o.label : (o && o.textContent != null ? o.textContent : "");
    return _normLabel(raw);
  }

  function _selectOptions(el) {
    if (el && el.options && typeof el.options.length === "number") {
      return Array.prototype.slice.call(el.options);
    }
    if (el && typeof el.querySelectorAll === "function") {
      try { return Array.prototype.slice.call(el.querySelectorAll("option")); } catch (_) {}
    }
    return [];
  }

  function _optionSummary(o, idx) {
    return {
      value: String(o.value == null ? "" : o.value),
      label: _optionLabel(o),
      index: idx,
      disabled: !!o.disabled,
      selected: o.selected === true
    };
  }

  function _asArr(v) { return Array.isArray(v) ? v : [v]; }

  function _planSelect(el, opts, selector) {
    var list = _selectOptions(el);
    var isMulti = el.multiple === true;
    var hasArr = (opts.values !== undefined) || (opts.labels !== undefined) || (opts.indices !== undefined);
    var hasSingle = (opts.value !== undefined) || (opts.label !== undefined) || (opts.index !== undefined);
    if (!hasArr && !hasSingle) {
      throw gaError("selectOption requires a matcher: value/label/index (single) or values/labels/indices (multiple): " + selector, "permanent", "bad_args");
    }
    var vals = opts.values !== undefined ? _asArr(opts.values) : null;
    var lbls = opts.labels !== undefined ? _asArr(opts.labels) : null;
    var idxs = opts.indices !== undefined ? _asArr(opts.indices) : null;
    var arrLen = 0;
    if (vals) arrLen = Math.max(arrLen, vals.length);
    if (lbls) arrLen = Math.max(arrLen, lbls.length);
    if (idxs) arrLen = Math.max(arrLen, idxs.length);
    if (arrLen > 1 && !isMulti) {
      throw gaError("select is not multiple; cannot select " + arrLen + " options: " + selector, "permanent", "not_multiple");
    }
    var hits = [];
    function addHit(idx) { if (hits.indexOf(idx) < 0) hits.push(idx); }
    function matchValue(wantV) {
      var wv = String(wantV);
      for (var a = 0; a < list.length; a++) if (String(list[a].value == null ? "" : list[a].value) === wv) addHit(a);
    }
    function matchLabel(wantL) {
      var wl = _normLabel(wantL);
      for (var b = 0; b < list.length; b++) if (_optionLabel(list[b]) === wl) addHit(b);
    }
    function matchIndex(ixRaw) {
      var ix = Number(ixRaw);
      if (!isFinite(ix) || Math.floor(ix) !== ix || ix < 0 || ix >= list.length) {
        throw gaError("option index out of range: " + String(ixRaw) + " (valid 0.." + Math.max(0, list.length - 1) + "): " + selector, "permanent", "option_not_found");
      }
      addHit(ix);
    }
    if (opts.value !== undefined) matchValue(opts.value);
    if (opts.label !== undefined) matchLabel(opts.label);
    if (opts.index !== undefined) matchIndex(opts.index);
    if (vals) for (var i = 0; i < vals.length; i++) matchValue(vals[i]);
    if (lbls) for (var j = 0; j < lbls.length; j++) matchLabel(lbls[j]);
    if (idxs) for (var k = 0; k < idxs.length; k++) matchIndex(idxs[k]);
    if (!hits.length) {
      var avail = [];
      for (var d = 0; d < list.length && d < 10; d++) avail.push({ value: String(list[d].value == null ? "" : list[d].value), label: _optionLabel(list[d]), index: d });
      var availStr = JSON.stringify(avail);
      if (availStr.length > 300) availStr = availStr.slice(0, 300) + "...";
      var matchers = { value: opts.value, label: opts.label, index: opts.index, values: opts.values, labels: opts.labels, indices: opts.indices };
      throw gaError("option not found in " + selector + " for " + JSON.stringify(matchers) +
                    "; available options (first " + avail.length + " of " + list.length + "): " + availStr, "permanent", "option_not_found");
    }
    hits.sort(function (a, b) { return a - b; });
    if (hits.length > 1 && !isMulti) {
      throw gaError("select is not multiple; matcher matched " + hits.length + " options (indices " + hits.join(",") + "): " + selector, "permanent", "not_multiple");
    }
    for (var h = 0; h < hits.length; h++) {
      if (list[hits[h]].disabled) {
        throw gaError("option is disabled: index=" + hits[h] + " value=" + JSON.stringify(String(list[hits[h]].value == null ? "" : list[hits[h]].value)) + " in " + selector, "permanent", "option_disabled");
      }
    }
    return { list: list, hits: hits, multiple: isMulti };
  }

  async function selectOption(selector, opts) {
    opts = opts || {};
    if (typeof opts !== "object" || Array.isArray(opts)) throw gaError("selectOption opts must be an object", "permanent", "bad_args");
    var prep = await _actionGate(function () {
      var el = queryUnique(selector);
      if (!el.isConnected) throw gaError("element is not connected to the document: " + selector, "transient");
      if (_tagOf(el) !== "SELECT") throw gaError("element is not a native <select>: " + selector + " (use snapshot + click for custom dropdowns)", "permanent", "not_select");
      if (isDisabled(el)) throw gaError("element is disabled: " + selector, "transient");
      return { el: el, plan: _planSelect(el, opts, selector) };
    }, opts);
    var el = prep.value.el;
    var plan = prep.value.plan;
    var list = plan.list;
    var beforeVal = String(el.value == null ? "" : el.value);
    var beforeSel = [];
    var changed = false;
    for (var j = 0; j < list.length; j++) {
      beforeSel.push(list[j].selected === true);
      var want = plan.hits.indexOf(j) >= 0;
      if (beforeSel[j] !== want) {
        try { list[j].selected = want; } catch (_) {}
        if (list[j].selected !== want) {
          try { list[j].selected = want; } catch (_) {}
        }
      }
    }
    var afterVal = String(el.value == null ? "" : el.value);
    if (afterVal !== beforeVal) changed = true;
    for (var j2 = 0; j2 < list.length; j2++) {
      if ((list[j2].selected === true) !== beforeSel[j2]) changed = true;
    }
    if (changed) {
      try { el.dispatchEvent(new Event("input", { bubbles: true, composed: true })); } catch (_) {}
      try { el.dispatchEvent(new Event("change", { bubbles: true })); } catch (_) {}
    }
    var selected = [];
    for (var k = 0; k < list.length; k++) if (list[k].selected === true) selected.push(_optionSummary(list[k], k));
    return _attachDialogs({ ok: true, selector: selector, multiple: plan.multiple, selected: selected, changed: changed });
  }

  /* ===== setFiles (DOM.setFileInputFiles via trusted CDP relay) ===== */
  var _ABS_PATH_RE = /^(?:[A-Za-z]:[\\/]|\\\\|\/)/;

  function _cdpErrText(e) {
    if (!e) return "";
    return String((e.message || "") + " " + (e.error || "") + " " + (e.code || ""));
  }

  async function setFiles(selector, paths, opts) {
    opts = opts || {};
    if (typeof selector !== "string" || !selector.trim()) throw gaError("selector must be a non-empty string", "permanent", "bad_args");
    if (typeof selector === "string" && parseRef(selector)) {
      throw gaError("setFiles does not support ref selectors: " + selector + " (use a CSS selector for the <input type=file>)", "permanent", "ref_not_supported");
    }
    if (!Array.isArray(paths) || paths.length < 1 || paths.length > 10) {
      throw gaError("paths must be an array of 1..10 absolute file paths", "permanent", "bad_args");
    }
    var clean = [];
    for (var i = 0; i < paths.length; i++) {
      if (typeof paths[i] !== "string") throw gaError("paths[" + i + "] must be a string", "permanent", "bad_args");
      var p = paths[i].trim();
      if (!p || !_ABS_PATH_RE.test(p) || /[\u0000\r\n]/.test(p)) {
        throw gaError("path must be absolute (e.g. C:\\dir\\file.pdf or /tmp/file.pdf): " + JSON.stringify(paths[i]), "permanent", "not_absolute");
      }
      clean.push(p);
    }
    var prep = await _actionGate(function () {
      var el = queryUnique(selector);
      if (!el.isConnected) throw gaError("element is not connected to the document: " + selector, "transient");
      if (_tagOf(el) !== "INPUT") throw gaError("element is not a file input: " + selector, "permanent", "no_file_input");
      var t = String(el.type || "").toLowerCase();
      if (t !== "file") throw gaError("element is not a file input (type=" + t + "): " + selector, "permanent", "no_file_input");
      if (isDisabled(el)) throw gaError("element is disabled: " + selector, "transient");
      return { el: el };
    }, opts);
    var el = prep.value.el;
    if (_docOf(el) !== document) {
      throw gaError("setFiles only supports elements in the main document (CDP DOM.querySelector is main-frame only): " + selector +
                    " is inside a same-origin iframe", "permanent", "frame_not_supported");
    }
    var inShadow = false;
    try { if (el.getRootNode && el.getRootNode() && el.getRootNode().host) inShadow = true; } catch (_) {}
    if (inShadow) throw gaError("shadow DOM file input is not reachable via DOM.querySelector: " + selector, "permanent", "shadow_input_unsupported");
    var calls = [
      { method: "DOM.getDocument", params: {}} ,
      { method: "DOM.querySelector", params: { nodeId: "$0.root.nodeId", selector: selector.trim() } },
      { method: "DOM.setFileInputFiles", params: { files: clean, nodeId: "$1.nodeId" } }
    ];
    var results;
    try {
      results = await cdp(calls);
    } catch (e) {
      var txt = _cdpErrText(e);
      if (/not found|file.*does not exist|no such file|path not found|cannot find/i.test(txt) && !/file input/i.test(txt)) {
        throw gaError("file not found on disk: " + JSON.stringify(clean), "permanent", "file_not_found");
      }
      if (/node|element|selector|No node|query/i.test(txt)) {
        throw gaError("file input query failed (DOM.querySelector): " + txt, "transient", "file_input_not_reachable");
      }
      throw e;
    }
    if (!Array.isArray(results) || results.length < 2) {
      throw gaError("CDP DOM relay returned no result for file input: " + selector, "transient", "file_input_not_reachable");
    }
    var q = results[1];
    var nodeId = q ? Number(q.nodeId) : 0;
    if (!nodeId || nodeId <= 0) {
      throw gaError("file input is not reachable via DOM.querySelector (nodeId=" + String(nodeId) + "): " + selector, "permanent", "file_input_not_reachable");
    }
    var fl = el.files;
    var files = [];
    if (fl && typeof fl.length === "number") {
      for (var f = 0; f < fl.length; f++) {
        var fi = fl[f];
        files.push({
          name: String(fi.name || ""),
          size: Number(fi.size || 0),
          lastModified: Number(fi.lastModified || 0),
          type: String(fi.type || "")
        });
      }
    }
    return _attachDialogs({ ok: true, selector: selector, count: files.length, files: files });
  }

  return {
    cdp: cdp,
    cdpCall: cdpCall,
    click: click,
    type: type,
    press: press,
    read: read,
    verify: verify,
    wait: wait,
    sleep: sleep,
    shot: shot,
    snapshot: snapshot,
    hover: hover,
    scrollIntoView: scrollIntoView,
    check: check,
    uncheck: uncheck,
    selectOption: selectOption,
    setFiles: setFiles,
    dialogs: dialogs
  };
})();
"""

def _ga_is_cmd_envelope(script):
    if not isinstance(script, str): return False
    t = script.strip()
    if not t.startswith("{"): return False
    try:
        obj = json.loads(t)
        return isinstance(obj, dict) and "cmd" in obj
    except Exception:
        return False

def _ga_split_phases(script):
    text = script.replace("\r\n", "\n").replace("\r", "\n")
    phases, cur = [], []
    for line in text.split("\n"):
        if line.strip() == _GA_PHASES_MARKER:
            phases.append("\n".join(cur).strip("\n"))
            cur = []
        else:
            cur.append(line)
    phases.append("\n".join(cur).strip("\n"))
    phases = [x for x in phases if x.strip()]
    return phases if phases else [""]

def _ga_origin(url):
    try:
        from urllib.parse import urlsplit
        u = urlsplit(str(url or ""))
        if u.scheme and u.netloc:
            host = u.hostname or ""
            if ":" in host and not host.startswith("["): host = "[" + host + "]"
            return f"{u.scheme}://{host}" + (f":{u.port}" if u.port else "")
        return u.scheme or "null"
    except Exception:
        return "null"

def _ga_location_probe(driver):
    try:
        r = driver.execute_js(_GA_PROBE_JS)
    except Exception:
        return None
    if not isinstance(r, dict): return None
    d = r.get("data") if "data" in r else None
    return d if isinstance(d, dict) else None

def _ga_wait_ready(driver, timeout_s=3.0, settle_s=0.0):
    if settle_s and settle_s > 0:
        time.sleep(settle_s)
    deadline = time.time() + max(0.1, float(timeout_s))
    while True:
        info = _ga_location_probe(driver)
        if info and info.get("url") and str(info.get("readyState", "")) in ("interactive", "complete"):
            return info
        if time.time() >= deadline:
            return None
        time.sleep(0.1)

def _ga_persist_shots(value, run_id=None):
    """Write data:image/png;base64 payloads to temp/ga_evidence/<run_id>/shots/ and return paths only."""
    state = {"dir": None, "n": 0}
    def out_dir():
        if state["dir"] is None:
            rid = run_id or (time.strftime("%Y%m%d_%H%M%S") + "_" + str(os.getpid()))
            d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "temp", "ga_evidence", rid, "shots")
            os.makedirs(d, exist_ok=True)
            state["dir"] = d
        return state["dir"]
    def save(s):
        payload = s.split(",", 1)[1] if "," in s else ""
        data = base64.b64decode(payload)
        state["n"] += 1
        path = os.path.join(out_dir(), "shot_%02d.png" % state["n"])
        with open(path, "wb") as f:
            f.write(data)
        return {"type": "image_path", "path": path, "bytes": len(data), "mime": "image/png"}
    def walk(v):
        if isinstance(v, str):
            if v.startswith("data:image/png;base64,") and len(v) > 64:
                return save(v)
            return v
        if isinstance(v, dict):
            out = {}
            for k, val in v.items():
                if k == "dataUrl" and isinstance(val, str) and val.startswith("data:image/png;base64,"):
                    saved = save(val)
                    out["path"] = saved["path"]
                    out["bytes"] = saved["bytes"]
                    out["mime"] = "image/png"
                else:
                    out[k] = walk(val)
            return out
        if isinstance(v, list):
            return [walk(x) for x in v]
        return v
    return walk(value), state["n"]

def _ga_normalize_error(err):
    """M1: keep bridge/helper errors structured -> (readable_msg, info_dict).

    The extension bridge / page helper raises errors as a dict
    {name, message, stack, kind?, code?}. Do not flatten that to str(dict):
    return a readable message plus a normalized info dict (stack kept as the
    first line, truncated to 200 chars, to avoid minified eval noise).
    """
    if isinstance(err, dict):
        name = err.get('name') or 'Error'
        message = err.get('message')
        if message is None:
            message = err.get('error') or err.get('msg') or err.get('detail')
        if message is None:
            message = str(err)
        message = str(message)
        info = {'name': str(name), 'message': message}
        stack = err.get('stack')
        if stack:
            info['stack'] = str(stack).splitlines()[0][:200]
        for k in ('kind', 'code'):
            v = err.get(k)
            if v is not None and str(v).strip():
                info[k] = str(v)
        return message, info
    text = str(err)
    return text, {'name': 'Error', 'message': text}


def _ga_downloads_poll(driver, since_ms, limit=10):
    """P1-2 (W5): poll the extension bridge for downloads started since since_ms.

    Sends the existing JSON cmd envelope {"cmd":"downloads","method":"poll",...}
    via driver.execute_js. The WS cmd branch returns the whole result object
    {ok:true, downloads:[...]} (no data wrapper -> TMWebDriver wraps as {'data': ...});
    a bare list is accepted too. Any exception / ok:false / unknown shape (old
    extension without the downloads cmd) -> silent None (zero regression).
    """
    try:
        _cmd = json.dumps({"cmd": "downloads", "method": "poll",
                           "since": int(since_ms), "limit": int(limit)})
        resp = driver.execute_js(_cmd)
    except Exception:
        return None
    if not isinstance(resp, dict):
        return None
    data = resp.get("data") if "data" in resp else resp
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        if data.get("ok") is False:
            return None
        dls = data.get("downloads")
        if isinstance(dls, list):
            return dls
    return None


def _ga_normalize_downloads(items, limit=10):
    """P1-2 (W5): cap to `limit` entries; filename > 400 chars is truncated + filename_truncated."""
    out = []
    try:
        seq = list(items or [])[:max(0, int(limit))]
    except Exception:
        return out
    for it in seq:
        if isinstance(it, dict):
            it = dict(it)
            fn = it.get("filename")
            if isinstance(fn, str) and len(fn) > 400:
                it["filename"] = fn[:400]
                it["filename_truncated"] = True
        out.append(it)
    return out


def _ga_normalize_newtabs(newTabs):
    """P1-2 (W5): normalize each entry to {id, url, title}; missing fields -> '' (drop ts etc.)."""
    out = []
    for t in (newTabs or []):
        if isinstance(t, dict):
            out.append({"id": t.get("id") if t.get("id") is not None else "",
                        "url": t.get("url") if t.get("url") is not None else "",
                        "title": t.get("title") if t.get("title") is not None else ""})
        else:
            out.append({"id": "", "url": "" if t is None else str(t), "title": ""})
    return out


def execute_js_rich(script, driver, no_monitor=False):
    last_html = None; visibility = None
    if not no_monitor:
        # Round-4: the baseline RPC also returns document.hidden (__vis) so the Python side
        # can choose visible-settle vs hidden-legacy BEFORE the blind sleep(1). _wej_baseline
        # mirrors get_html's cutlist=False finalize exactly (last_html byte-identical). In the
        # stub-test env _wej_baseline is undefined -> NameError -> except -> legacy get_html
        # fallback -> visibility stays None -> legacy sleep(1) path (receipt test sleeps==[1]).
        try:
            last_html, visibility = _wej_baseline(driver)
        except Exception:
            try: last_html = get_html(driver, cutlist=False, extra_js=temp_monitor_js, maxchars=9999999)
            except: pass
    result = None;  error_msg = None;  error_info = None;  reloaded = False; newTabs = []
    phases_summary = None
    _t0_ms = None  # P1-2 (W5): script start (ms) for downloads poll; envelope path stays None
    before_sids = set(driver.get_session_dict().keys()); response = {}
    try:
        print(f"Executing: {script[:250]} ...")
        _script = script if isinstance(script, str) else str(script)
        _is_envelope = _ga_is_cmd_envelope(_script)
        if _is_envelope:
            # Preserve the driver JSON cmd-envelope protocol unchanged.
            response = driver.execute_js(_script)
            result = response['data'] if 'data' in response else response.get('result')
            if response.get('closed', 0) == 1: reloaded = True
        else:
            _phases = _ga_split_phases(_script)
            try: _t0_ms = int(time.time() * 1000)  # P1-2 (W5): multi-phase starts at first phase
            except Exception: _t0_ms = None
            if len(_phases) <= 1:
                # Single-phase: inline helper prelude only, zero extra host RPC.
                _code = _GA_HELPERS_JS + "\n" + (_phases[0] if _phases else _script)
                response = driver.execute_js(_code)
                result = response['data'] if 'data' in response else response.get('result')
                if response.get('closed', 0) == 1: reloaded = True
            else:
                _initial = _ga_wait_ready(driver, timeout_s=3.0, settle_s=0.0)
                if not _initial or not _initial.get('url'):
                    raise RuntimeError("multi-phase script: cannot read initial page location")
                _initial_origin = _ga_origin(_initial.get('url'))
                _last_url = _initial.get('url')
                phases_summary = []
                result = None
                for _idx, _phase in enumerate(_phases):
                    _resp = driver.execute_js(_GA_HELPERS_JS + "\n" + _phase)
                    response = _resp if isinstance(_resp, dict) else {}
                    _closed = response.get('closed', 0) == 1
                    if _closed: reloaded = True
                    _val = response['data'] if 'data' in response else response.get('result')
                    if _idx == len(_phases) - 1:
                        result = _val
                    _rec = {"index": _idx + 1, "ok": True}
                    if _closed: _rec["navigated"] = True
                    # Multi-phase only: allow an in-flight navigation to begin, wait for the
                    # document to become ready, and enforce same-origin continuation.
                    _info = _ga_wait_ready(driver, timeout_s=3.0,
                                           settle_s=0.12 if _idx < len(_phases) - 1 else 0.03)
                    if _info is None:
                        raise RuntimeError(f"phase {_idx + 1}: navigation did not become ready within 3s")
                    _url = _info.get('url') or _last_url
                    _origin = _ga_origin(_url)
                    if _initial_origin and _origin != _initial_origin:
                        raise RuntimeError(f"cross-origin navigation blocked in multi-phase script: {_initial_origin} -> {_origin}")
                    if _url != _last_url:
                        _rec["url_changed"] = True; reloaded = True
                    _last_url = _url
                    _rec["url"] = _url
                    phases_summary.append(_rec)
    except Exception as e:
        _raw_error = e.args[0] if e.args else str(e)
        try:
            error_msg, error_info = _ga_normalize_error(_raw_error)
        except NameError:
            # AST-extracted stub test env may not define the module helper.
            _txt = "" if _raw_error is None else str(_raw_error)
            error_msg, error_info = (_txt if _txt else "script failed"), {'name': 'Error', 'message': _txt}
        print(f"Error: {error_msg}")
    try:
        if result is not None and not _ga_is_cmd_envelope(script if isinstance(script, str) else str(script)):
            result, _shot_count = _ga_persist_shots(result)
    except Exception as _e:
        print(f"Shot persist warning: {_e}")
    # Legacy status describes the wrapper, not whether the intended action succeeded.
    execution_status = ('failed' if error_msg is not None else
                        'result_received' if 'data' in response else 'unverifiable')
    rr = {
        "status": "failed" if error_msg is not None else "success",
        "execution_status": execution_status,
        "js_return": result,
        "tab_id": driver.default_session_id
    }
    if phases_summary is not None:
        rr['phases'] = phases_summary
    if execution_status == 'unverifiable':
        rr['execution_note'] = "未收到脚本执行结果；不能据此确认动作成功，请先检查页面状态，避免盲目重试。"
    if reloaded: rr['reloaded'] = reloaded
    if response.get('newTabs'): rr['newTabs'] = response['newTabs']
    else:
        after = driver.get_session_dict()
        new_sids = {k: v for k, v in after.items() if k not in before_sids}
        if new_sids:
            newTabs = [{'id': k, 'url': v} for k, v in new_sids.items()]
            rr['newTabs'] = newTabs
            rr['suggestion'] = "页面已刷新，以上新标签页在执行期间连接。"
    if error_msg is not None:
        rr['error'] = error_msg
        if error_info:
            if error_info.get('kind'): rr['kind'] = error_info['kind']
            if error_info.get('code'): rr['code'] = error_info['code']
            rr['error_info'] = error_info
    # === P1-2 (W5): newTabs normalization + switch-tab hint + downloads auto-collect ===
    # Best-effort only: any failure (incl. the AST-extracted receipt stub env, which has no
    # time.time / _ga_downloads_poll / _ga_normalize_newtabs) is swallowed and leaves rr as-is.
    try:
        if rr.get('newTabs'):
            try:
                rr['newTabs'] = _ga_normalize_newtabs(rr.get('newTabs'))
            except Exception:
                pass
            if rr.get('status') == 'success' and not rr.get('hint'):
                rr['hint'] = ("新标签已打开（newTabs）。可用 web_execute_js(switch_tab_id=<id>) 切到该标签，"
                              "或 web_scan(tabs_only=true) 查看所有标签。")
    except Exception:
        pass
    try:
        if _t0_ms is not None and 'downloads' not in rr:
            _dls = _ga_downloads_poll(driver, _t0_ms - 500)
            if _dls:
                _dls = _ga_normalize_downloads(_dls, limit=10)
                if _dls:
                    rr['downloads'] = _dls
                    try:
                        if any(isinstance(_x, dict) and _x.get('state') == 'inProgress' for _x in _dls):
                            rr['downloads_hint'] = ('有下载仍在进行中（state=inProgress）：可用 web_execute_js(script='
                                                    '\'{"cmd":"downloads","method":"poll","since":<startTime>}\')'
                                                    ' 再次查询，或 await __ga.sleep(500) 后再查。')
                    except Exception:
                        pass
    except Exception:
        pass
    if no_monitor: return rr
    # Round-4 visible-tab fast path: when the baseline reported the tab is VISIBLE
    # (document.hidden === False) and no reload/newTabs invalidated the baseline, replace the
    # blind sleep(1) + separate MEGA2 collect with ONE settle+collect RPC (in-page
    # MutationObserver quiet-period settle, cap<=1000ms, then stopStrMonitor+optHTML). Same RPC
    # count as MEGA2, no probe RPC. Any failure returns None -> falls through to the exact
    # legacy sleep(1)+MEGA2 below. Hidden/unknown visibility (None/True) keeps the legacy path
    # untouched (zero regression; hidden timer clamp makes an in-page settle overshoot).
    if visibility is False and not reloaded and not rr.get('newTabs') and last_html is not None:
        _vis_rr = _wej_visible_settle(driver, last_html, rr, newTabs)
        if _vis_rr is not None:
            return _vis_rr
    # Round-1 settle: a single blind sleep(1) before the collect. The default (monitor)
    # path carries NO in-page probe RPC. On a hidden (background) tab Chrome clamps
    # timers to ~1Hz, so an in-page adaptive settle overshoots and its probe RPC is
    # pure waste (~300ms measured on a hidden tab); a fixed sleep(1) gives identical
    # timing on hidden AND visible tabs with zero extra RPC. Round-2's MEGA3 adaptive
    # settle is reverted (see temp/wej_findings.md). MEGA2/legacy collect below unchanged.
    time.sleep(1)
    # === Round-1 fast collect (MEGA-lite) ===
    # Merge stopStrMonitor (transients) + optHTML(false) (post-action page H1) into a
    # SINGLE execute_js RPC, replacing legacy get_temp_texts (RPC3) + get_html's optHTML
    # JS (RPC4-JS). Guarded so ANY build/shape/runtime failure falls through to the exact
    # legacy collect below. In the stub-test env _wej_build_mega2 is undefined -> NameError
    # -> _mega2 None -> legacy path runs unchanged. The sleep(1) above is untouched.
    _mega2 = None
    try:
        _mega2 = _wej_build_mega2()
    except Exception:
        _mega2 = None
    if _mega2 is not None and not reloaded and len(newTabs) == 0 and last_html is not None:
        try:
            _resp2 = _exec_js_maybe_skip_grace(driver, _mega2)
            _d2 = _resp2.get('data') if isinstance(_resp2, dict) else None
            if isinstance(_d2, dict) and '__wejTr' in _d2 and '__wejH1' in _d2:
                _tr = list(set(_d2.get('__wejTr') or []))
                _cur = _wej_finalize_html(_d2.get('__wejH1') or '')
                diff_data = find_changed_elements(last_html, _cur)
                change_count = diff_data.get('changed', 0)
                top_change = diff_data.get('top_change', '')
                diff_summary = f"DOM变化量: {change_count}"
                if top_change: diff_summary += f"\n最显著变化:\n{top_change}"
                if change_count == 0 and not _tr and len(newTabs) == 0:
                    diff_summary += " (页面无变化)"
                    rr['suggestion'] = "页面无明显变化"
                rr['transients'] = _tr
                rr['diff'] = diff_summary
                return rr
        except Exception:
            pass
    # === Legacy collect (exact current behavior; also the stub-test fallback) ===
    if not reloaded:
        try: rr['transients'] = get_temp_texts(driver)
        except: rr['transients'] = []
    if not reloaded and len(newTabs) == 0:
        try:
            current_html = get_html(driver, cutlist=False, maxchars=9999999)
            if last_html is None: raise Exception("no baseline")
            diff_data = find_changed_elements(last_html, current_html)
            change_count = diff_data.get('changed', 0)
            top_change = diff_data.get('top_change', '')
            diff_summary = f"DOM变化量: {change_count}"
            if top_change: diff_summary += f"\n最显著变化:\n{top_change}"
            transients = rr.get('transients', [])
            if change_count == 0 and not transients and len(newTabs) == 0:
                diff_summary += " (页面无变化)"
                rr['suggestion'] = "页面无明显变化"
        except:
            diff_summary = "页面变化监控不可用"
        rr['diff'] = diff_summary
    return rr
def semantic_snapshot(driver, opts=None):
    opts_js = {}
    if isinstance(opts, dict):
        for k in ("scope", "includeText", "maxNodes", "maxChars"):
            if k in opts and opts[k] is not None:
                opts_js[k] = opts[k]
    script = "return await __ga.snapshot(" + json.dumps(opts_js, ensure_ascii=False) + ");"
    rr = execute_js_rich(script, driver, no_monitor=True)
    if rr.get("status") == "failed":
        out = {
            "ok": False,
            "status": "failed",
            "mode": "semantic",
            "error": rr.get("error") or "semantic snapshot failed",
            "tab_id": rr.get("tab_id"),
        }
        for k in ("kind", "code"):
            if rr.get(k) is not None: out[k] = rr[k]
        return out
    ret = rr.get("js_return")
    if not isinstance(ret, dict):
        return {
            "ok": False,
            "status": "failed",
            "mode": "semantic",
            "error": "semantic snapshot returned non-object payload",
            "tab_id": rr.get("tab_id"),
        }
    if ret.get("ok") is False:
        out = {
            "ok": False,
            "status": "failed",
            "mode": "semantic",
            "error": ret.get("error") or "semantic snapshot failed",
            "tab_id": rr.get("tab_id"),
        }
        for k in ("kind", "code"):
            if ret.get(k) is not None: out[k] = ret[k]
        return out
    out = dict(ret)
    out["status"] = "success"
    out["mode"] = "semantic"
    if "tab_id" in rr:
        out["tab_id"] = rr["tab_id"]
    return out
