/* commera-plugin-api: 1 */
const n = {
  sidebar: [
    {
      name: "open",
      label: "CRM",
      requires: "CRM Lead",
      run: ({ openUrl: e }) => e("/crm")
    }
  ]
};
export {
  n as default
};
