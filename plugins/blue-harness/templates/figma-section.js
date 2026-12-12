// Call from the remote Figma MCP use_figma tool in the configured service file.
// Revision frames remain separate so previously approved exports can be traced.
async function prepareIssueFrames(target, revision, states, title = "") {
  const namespace = "blueHarness";
  function tagged(parent, key, value) {
    const matches = parent.children.filter(node => node.getSharedPluginData(namespace, key) === value);
    if (matches.length > 1) throw new Error("같은 식별자의 Figma 노드가 여러 개입니다: " + value);
    return matches[0];
  }
  function mark(node, key, value) {
    node.setSharedPluginData(namespace, key, value);
    return node;
  }
  const pages = figma.root.children.filter(page => page.name === target.page);
  if (pages.length > 1) throw new Error("서비스 작업 페이지 이름이 중복됩니다.");
  const page = pages[0] || figma.createPage();
  if (!pages.length) page.name = target.page;
  const archives = figma.root.children.filter(node => node.name === "이슈 보관");
  if (archives.length > 1) throw new Error("서비스 보관 페이지 이름이 중복됩니다.");
  await Promise.all([page, ...archives].map(node => node.loadAsync()));
  const widest = nodes => Math.max(0, ...nodes.map(node => node.x + node.width));
  const lowest = nodes => Math.max(0, ...nodes.map(node => node.y + node.height));
  const matches = [page, ...archives].map(node => tagged(node, "issue", target.section)).filter(Boolean);
  if (matches.length > 1) throw new Error("이슈 섹션이 작업·보관 페이지에 중복됩니다.");
  let section = matches[0];
  if (!section) {
    const right = widest(page.children);
    section = mark(figma.createSection(), "issue", target.section);
    page.appendChild(section);
    section.name = title ? target.section + " · " + title : target.section;
    section.x = right + 160;
    section.y = 0;
  }
  const revisionKey = target.run + "/" + revision;
  let group = tagged(section, "revision", revisionKey);
  if (!group) {
    const bottom = lowest(section.children);
    group = mark(figma.createFrame(), "revision", revisionKey);
    section.appendChild(group);
    group.name = revisionKey;
    group.clipsContent = false;
    group.fills = [];
    group.x = 64;
    group.y = bottom + 80;
  }
  const frames = {};
  for (const state of states) {
    let frame = tagged(group, "state", state.id);
    if (!frame) {
      const right = widest(group.children);
      frame = mark(figma.createFrame(), "state", state.id);
      group.appendChild(frame);
      frame.name = state.title;
      frame.resize(...state.viewport);
      frame.x = right + 48;
      frame.y = 0;
    }
    frames[state.id] = frame.id;
  }
  group.resize(widest(group.children) + 48, lowest(group.children) + 48);
  section.resizeWithoutConstraints(widest(section.children) + 64, lowest(section.children) + 64);
  return {file: target.file, section: target.section, run: target.run, section_id: section.id, frames};
}
